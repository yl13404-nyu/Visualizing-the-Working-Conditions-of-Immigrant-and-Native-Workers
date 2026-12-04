"""Clean the ACS PUMS person extracts into employee-level analysis files.

Input  (made by download_data.py):
    preprocessed_data/acs1_<year>_person.parquet           1-year samples 2009-2024 (no 2020)
    preprocessed_data/acs5_2020_2024_person.parquet        2020-2024 5-year sample
    cleaned_data/cpi_u_annual_avg.csv                     CPI-U annual averages (BLS)
    raw_data/dictionaries/PUMS_Data_Dictionary_2020-2024.csv   (INDP -> sector)

Output:
    cleaned_data/employees_acs1_2009_2024.parquet   View 3 (time series), one row per employee
    cleaned_data/employees_acs5_2020_2024.parquet   Views 1 & 2 (cross-section)
    cleaned_data/cleaning_summary.csv               rows kept after each filter, per sample

The rules (sample filters, weeks-worked method (a), CPI adjustment, trimming,
education groups, industry sectors) are documented in
data_processing/DATA_PROCESSING.md. The constants below are the single source
of truth; change them here and re-run.

Usage (from the project root):
    python v1/data_processing/clean_pums.py
    python v1/data_processing/clean_pums.py --only-5yr
    python v1/data_processing/clean_pums.py --years 2018 2019
      (note: the 1-year output file then contains only the listed years)
"""

from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

# numexpr (multithreaded acceleration pandas uses on large arrays) gave
# irreproducible results on this machine, so it is turned off.
pd.set_option("compute.use_numexpr", False)

ROOT = Path(__file__).resolve().parent.parent.parent  # project root (v1/data_processing/ -> root)
EXTRACT_DIR = ROOT / "preprocessed_data"
OUT_DIR = ROOT / "cleaned_data"
CPI_PATH = ROOT / "cleaned_data" / "cpi_u_annual_avg.csv"
DICT_5YR = ROOT / "raw_data" / "dictionaries" / "PUMS_Data_Dictionary_2020-2024.csv"

OUT_1YR = OUT_DIR / "employees_acs1_2009_2024.parquet"
OUT_5YR = OUT_DIR / "employees_acs5_2020_2024.parquet"
SUMMARY = OUT_DIR / "cleaning_summary.csv"

ONE_YEAR_YEARS = [y for y in range(2009, 2025) if y != 2020]

# ----------------------------- sample rules -------------------------------- #
AGE_MIN, AGE_MAX = 25, 64            # prime working age; education is complete
EMPLOYEE_COW = {1, 2, 3, 4, 5}       # private for-profit/non-profit, local/state/federal gov
ARMED_FORCES_ESR = {4, 5}            # excluded
BASE_YEAR = 2024                     # real wages are in 2024 dollars
FED_MIN_WAGE = 7.25                  # trimming floor = half of this (nominal $/h)
TRIM_LOW = FED_MIN_WAGE / 2
TRIM_HIGH_PCTL = 0.99                # weighted, within each sample
MAX_TRIMMED_SHARE = 0.10             # sanity check: stop if more rows than this are trimmed

# ------------------------ weeks worked: method (a) ------------------------- #
# WKW (through 2018) is an interval code. From 2019 the exact WKWN is binned
# into the same intervals, and every year uses the interval midpoint.
WKW_INTERVALS = {  # code: (low, high)
    1: (50, 52), 2: (48, 49), 3: (40, 47), 4: (27, 39), 5: (14, 26), 6: (1, 13),
}
WKW_MIDPOINT = {k: (lo + hi) / 2 for k, (lo, hi) in WKW_INTERVALS.items()}
# -> {1: 51.0, 2: 48.5, 3: 43.5, 4: 33.0, 5: 20.0, 6: 7.0}

# ---------------------------- education groups ----------------------------- #
# SCHL codes 01-24 have been stable since 2008.
EDU_GROUPS = [  # (order, label, SCHL low, SCHL high)
    (1, "Less than high school", 1, 15),
    (2, "High school / GED", 16, 17),
    (3, "Some college, no degree", 18, 19),
    (4, "Associate degree", 20, 20),
    (5, "Bachelor's degree", 21, 21),
    (6, "Graduate degree", 22, 24),
]

# ----------------------------- industry sectors ---------------------------- #
# Prefix of the INDP label in the 2020-2024 dictionary (e.g. "MFG-...").
SECTOR_LABELS = {
    "AGR": "Agriculture, forestry, fishing & hunting",
    "EXT": "Mining, quarrying, oil & gas",
    "UTL": "Utilities",
    "CON": "Construction",
    "MFG": "Manufacturing",
    "WHL": "Wholesale trade",
    "RET": "Retail trade",
    "TRN": "Transportation & warehousing",
    "INF": "Information",
    "FIN": "Finance, insurance & real estate",
    "PRF": "Professional, scientific, management & admin services",
    "EDU": "Educational services",
    "MED": "Health care",
    "SCA": "Social assistance",
    "ENT": "Arts, entertainment, accommodation & food",
    "SRV": "Other services",
    "ADM": "Public administration",
    "MIL": "Military",
}

INPUT_COLS = ["ST", "STATE", "AGEP", "SEX", "RAC1P", "HISP", "NATIVITY", "CIT", "YOEP",
              "ENG", "SCHL", "ESR", "COW", "WKHP", "WKW", "WKWN", "INDP",
              "NAICSP", "OCCP", "WAGP", "ADJINC", "PWGTP"]

OUT_SCHEMA = pa.schema([
    ("SAMPLE", pa.string()),            # acs1_2019 / acs5_2020_2024
    ("YEAR", pa.int16()),               # survey year (end year for the 5-year sample)
    ("ST", pa.string()),
    ("AGEP", pa.int16()),
    ("SEX", pa.string()),
    ("RAC1P", pa.string()),
    ("HISP", pa.string()),
    ("NATIVITY", pa.string()),
    ("immigrant", pa.bool_()),          # NATIVITY == 2 (foreign born)
    ("CIT", pa.string()),
    ("YOEP", pa.int16()),
    ("ENG", pa.string()),
    ("SCHL", pa.int8()),
    ("edu_group", pa.int8()),
    ("edu_label", pa.string()),
    ("COW", pa.int8()),
    ("ESR", pa.int8()),
    ("INDP", pa.string()),
    ("NAICSP", pa.string()),
    ("OCCP", pa.string()),
    ("sector_code", pa.string()),       # 5-year sample only
    ("sector_label", pa.string()),
    ("WKHP", pa.int16()),
    ("WKW", pa.int8()),                 # original interval code (null from 2019)
    ("WKWN", pa.int8()),                # original exact weeks (null before 2019)
    ("weeks_bin", pa.int8()),           # method (a): WKW, or WKWN binned to WKW codes
    ("weeks_mid", pa.float32()),        # method (a): interval midpoint
    ("WAGP", pa.int32()),
    ("ADJINC", pa.int32()),
    ("wage_nominal", pa.float64()),     # WAGP*ADJINC/1e6, survey-year dollars
    ("cpi_to_base", pa.float64()),      # CPI[2024] / CPI[year]; 1.0 for the 5-year sample
    ("wage_real", pa.float64()),        # annual wage, 2024 dollars
    ("hourly_wage_nominal", pa.float64()),  # wage_nominal / (WKHP * weeks_mid)
    ("hourly_wage_real", pa.float64()),     # wage_real   / (WKHP * weeks_mid)  <- main measure
    ("hourly_wage_real_exact", pa.float64()),  # wage_real / (WKHP * WKWN), 2019+ only (sensitivity)
    ("PWGTP", pa.int32()),
])


# --------------------------------------------------------------------------- #
def load_cpi() -> dict[int, float]:
    if not CPI_PATH.exists():
        sys.exit(f"missing {CPI_PATH}; run v1/data_processing/download_data.py first")
    cpi = pd.read_csv(CPI_PATH)
    cpi = cpi[cpi["months"] == 12]
    return dict(zip(cpi["year"].astype(int), cpi["cpi_u_annual_avg"].astype(float)))


def load_sector_map() -> dict[int, str]:
    """INDP code (int) -> 3-letter sector prefix, from the 2020-2024 dictionary."""
    out = {}
    with open(DICT_5YR, newline="", encoding="latin-1") as fh:
        for row in csv.reader(fh):
            if len(row) >= 7 and row[0] == "VAL" and row[1] == "INDP":
                code, label = row[4], row[6]
                prefix = label[:3]
                if code.isdigit() and label[3:4] == "-" and prefix in SECTOR_LABELS:
                    out[int(code)] = prefix
    if not out:
        sys.exit(f"could not read INDP labels from {DICT_5YR}")
    return out


def weighted_quantile(x: np.ndarray, w: np.ndarray, q: float) -> float:
    order = np.argsort(x)
    cw = np.cumsum(w[order], dtype=np.float64)
    return float(x[order][np.searchsorted(cw, q * cw[-1])])


def to_int(s: pd.Series) -> pd.Series:
    return pd.to_numeric(s, errors="coerce").astype("Int64")


def weeks_bin_from_wkwn(wkwn: pd.Series) -> pd.Series:
    out = pd.Series(pd.NA, index=wkwn.index, dtype="Int64")
    for code, (lo, hi) in WKW_INTERVALS.items():
        out[(wkwn >= lo) & (wkwn <= hi)] = code
    return out


# --------------------------------------------------------------------------- #
def clean_sample(path: Path, sample: str, year: int, cpi_factor: float,
                 sector_map: dict[int, str] | None) -> tuple[pd.DataFrame, dict]:
    available = pq.read_schema(path).names
    cols = [c for c in INPUT_COLS if c in available]
    table = pq.read_table(path, columns=cols)
    steps = {"sample": sample, "all_persons": table.num_rows}

    # Cheap age filter in Arrow before converting to pandas.
    age = table["AGEP"]
    table = table.filter(pc.and_(pc.greater_equal(age, AGE_MIN),
                                 pc.less_equal(age, AGE_MAX)))
    df = table.to_pandas()
    steps[f"age_{AGE_MIN}_{AGE_MAX}"] = len(df)
    if "ST" not in df and "STATE" in df:  # renamed in recent files
        df["ST"] = df["STATE"]

    for c in ("COW", "ESR", "SCHL", "WKW"):
        df[c] = to_int(df[c]) if c in df else pd.Series(pd.NA, index=df.index, dtype="Int64")
    if "WKWN" not in df:
        df["WKWN"] = pd.Series(pd.NA, index=df.index, dtype="Int64")
    df["WKWN"] = df["WKWN"].astype("Int64")

    df = df[df["COW"].isin(EMPLOYEE_COW)]
    steps["employees_cow_1_5"] = len(df)

    df = df[~df["ESR"].isin(ARMED_FORCES_ESR)]
    steps["not_armed_forces"] = len(df)

    # Weeks worked, method (a).
    df["weeks_bin"] = df["WKW"].where(df["WKW"].notna(), weeks_bin_from_wkwn(df["WKWN"]))
    df["weeks_mid"] = df["weeks_bin"].map(WKW_MIDPOINT).astype("float64")

    df = df[(df["WKHP"] > 0) & df["weeks_mid"].notna()]
    steps["positive_hours_and_weeks"] = len(df)

    df = df[df["WAGP"] > 0]
    steps["positive_wage"] = len(df)

    # Plain NumPy arithmetic on fresh float64 arrays, so the masks used for the
    # counts and for the filter are the same objects.
    wkhp = df["WKHP"].to_numpy(dtype=np.float64)
    weeks_mid = df["weeks_mid"].to_numpy(dtype=np.float64)
    wkwn = df["WKWN"].to_numpy(dtype=np.float64, na_value=np.nan)
    wagp = df["WAGP"].to_numpy(dtype=np.float64)
    adjinc = df["ADJINC"].to_numpy(dtype=np.float64)

    wage_nominal = wagp * adjinc / 1e6
    wage_real = wage_nominal * cpi_factor
    hourly_nominal = wage_nominal / (wkhp * weeks_mid)
    hourly_real = wage_real / (wkhp * weeks_mid)
    with np.errstate(invalid="ignore", divide="ignore"):
        hourly_real_exact = wage_real / (wkhp * wkwn)

    df["wage_nominal"] = wage_nominal
    df["cpi_to_base"] = cpi_factor
    df["wage_real"] = wage_real
    df["hourly_wage_nominal"] = hourly_nominal
    df["hourly_wage_real"] = hourly_real
    df["hourly_wage_real_exact"] = hourly_real_exact

    # Trim implausible hourly wages: below half the federal minimum (nominal)
    # or above the weighted 99th percentile of this sample.
    high = weighted_quantile(hourly_real, df["PWGTP"].to_numpy(dtype=np.float64),
                             TRIM_HIGH_PCTL)
    too_low = hourly_nominal < TRIM_LOW
    too_high = hourly_real > high
    keep = ~(too_low | too_high)
    steps["trimmed_low"] = int(too_low.sum())
    steps["trimmed_high"] = int(too_high.sum())
    steps["p99_hourly_wage_real"] = round(high, 2)
    df = df[keep].copy()
    steps["final_rows"] = len(df)
    # Normally ~3% of rows are trimmed. Anything far off means a bad read.
    trimmed_share = 1 - steps["final_rows"] / max(steps["positive_wage"], 1)
    counts_agree = (steps["positive_wage"] - steps["final_rows"]
                    == int((too_low | too_high).sum()))
    if (trimmed_share > MAX_TRIMMED_SHARE or not (20 < high < 1000)
            or steps["trimmed_low"] == 0 or not counts_agree):
        raise RuntimeError(
            f"{sample}: sanity check failed (trimmed {trimmed_share:.1%}, "
            f"p99 = {high:.2f}); re-run, and inspect the extract if it repeats")

    # Derived categories.
    df["immigrant"] = df["NATIVITY"].astype(str) == "2"
    df["edu_group"] = pd.Series(pd.NA, index=df.index, dtype="Int64")
    df["edu_label"] = pd.Series(pd.NA, index=df.index, dtype="object")
    for order, label, lo, hi in EDU_GROUPS:
        m = df["SCHL"].between(lo, hi).fillna(False).astype(bool)
        df.loc[m, "edu_group"] = order
        df.loc[m, "edu_label"] = label
    if sector_map is not None:
        prefix = to_int(df["INDP"]).map(sector_map)
        # A few civilians carry a military industry code; the dashboard
        # compares civilian industries only, so drop them.
        df = df[prefix != "MIL"].copy()
        prefix = prefix[df.index]
        steps["dropped_military_industry"] = steps["final_rows"] - len(df)
        steps["final_rows"] = len(df)
        df["sector_code"] = prefix
        df["sector_label"] = prefix.map(SECTOR_LABELS)
    else:
        df["sector_code"] = None
        df["sector_label"] = None

    df["SAMPLE"] = sample
    df["YEAR"] = year
    steps["immigrant_rows"] = int(df["immigrant"].sum())
    steps["weighted_employees"] = int(df["PWGTP"].sum())
    steps["weighted_immigrant_share"] = round(
        float(df.loc[df["immigrant"], "PWGTP"].sum() / df["PWGTP"].sum()), 4)

    for f in OUT_SCHEMA:
        if f.name not in df:
            df[f.name] = None
    return df[OUT_SCHEMA.names], steps


def to_table(df: pd.DataFrame) -> pa.Table:
    arrays = []
    for f in OUT_SCHEMA:
        s = df[f.name]
        if pa.types.is_string(f.type):
            arr = pa.array(s.astype("string"))
        elif pa.types.is_integer(f.type):
            arr = pa.array(to_int(s))
        elif pa.types.is_floating(f.type):
            arr = pa.array(pd.to_numeric(s, errors="coerce").astype("float64"),
                           from_pandas=True)
        else:
            arr = pa.array(s.astype(bool))
        arrays.append(arr.cast(f.type))
    return pa.Table.from_arrays(arrays, schema=OUT_SCHEMA)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Clean ACS PUMS extracts.")
    p.add_argument("--years", type=int, nargs="+", default=ONE_YEAR_YEARS)
    p.add_argument("--only-5yr", action="store_true")
    p.add_argument("--skip-5yr", action="store_true")
    args = p.parse_args(argv)

    cpi = load_cpi()
    if BASE_YEAR not in cpi:
        sys.exit(f"CPI has no complete year {BASE_YEAR}")
    summary = []

    if not args.only_5yr:
        writer = pq.ParquetWriter(OUT_1YR.with_suffix(".parquet.part"), OUT_SCHEMA,
                                  compression="zstd")
        try:
            for y in args.years:
                path = EXTRACT_DIR / f"acs1_{y}_person.parquet"
                if not path.exists():
                    print(f"skip {y}: {path.name} not found")
                    continue
                df, steps = clean_sample(path, f"acs1_{y}", y,
                                         cpi[BASE_YEAR] / cpi[y], None)
                writer.write_table(to_table(df))
                summary.append(steps)
                print(f"acs1_{y}: {steps['all_persons']:,} -> {steps['final_rows']:,} employees, "
                      f"immigrant share {steps['weighted_immigrant_share']:.1%}")
        finally:
            writer.close()
        OUT_1YR.with_suffix(".parquet.part").replace(OUT_1YR)
        print(f"wrote {OUT_1YR.relative_to(ROOT)}")

    if not args.skip_5yr:
        path = EXTRACT_DIR / "acs5_2020_2024_person.parquet"
        if path.exists():
            df, steps = clean_sample(path, "acs5_2020_2024", 2024, 1.0, load_sector_map())
            pq.write_table(to_table(df), OUT_5YR, compression="zstd")
            summary.append(steps)
            print(f"acs5_2020_2024: {steps['all_persons']:,} -> {steps['final_rows']:,} employees, "
                  f"immigrant share {steps['weighted_immigrant_share']:.1%}")
            print(f"wrote {OUT_5YR.relative_to(ROOT)}")
        else:
            print(f"skip 5-year: {path.name} not found")

    if summary:
        new = pd.DataFrame(summary)
        if SUMMARY.exists():
            old = pd.read_csv(SUMMARY)
            new = pd.concat([old[~old["sample"].isin(new["sample"])], new])
        new.sort_values("sample").to_csv(SUMMARY, index=False)
        print(f"wrote {SUMMARY.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
