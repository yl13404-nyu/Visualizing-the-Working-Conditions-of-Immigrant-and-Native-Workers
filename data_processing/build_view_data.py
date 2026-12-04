"""Aggregate the cleaned employee files into small tables for the three views.

Input:
    cleaned_data/employees_acs5_2020_2024.parquet   Views 1 & 2
    cleaned_data/employees_acs1_2009_2024.parquet   View 3

Output (v1/view_data/):
    view1_view2_edu_industry.csv
        One row per (education level x industry) cell, including "all" margins:
        edu_group 0 = all education levels, sector_code "ALL" = all industries.
        - View 1 (lines over education): rows with sector_code = selected
          industry (or ALL), edu_group 1-6.
        - View 2 (dumbbell over industries): rows with edu_group = selected
          level (or 0), sector_code != ALL.
        Every pre-filtered combination is precomputed, so linking the two
        views is a lookup, not a recomputation.
    view3_by_year.csv
        One row per survey year 2009-2024. 2020 is present with empty values
        (no standard 1-year PUMS) so the chart can break the line there.
    view_data.json
        Both tables plus labels, ordering, units and notes, for a D3/JS front end.

All statistics are weighted by PWGTP. Medians are weighted medians.
Hourly wages are real 2024 dollars, weeks worked by method (a)
(see DATA_PROCESSING.md). Cells with fewer than MIN_N unweighted
respondents in either group are flagged low_sample.

Usage (from the project root):
    python v1/data_processing/build_view_data.py
"""

from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

pd.set_option("compute.use_numexpr", False)  # see clean_pums.py

VERSION_DIR = Path(__file__).resolve().parent.parent  # v1/
ROOT = VERSION_DIR.parent                              # project root (shared data)
IN_5YR = ROOT / "cleaned_data" / "employees_acs5_2020_2024.parquet"
IN_1YR = ROOT / "cleaned_data" / "employees_acs1_2009_2024.parquet"
OUT_DIR = VERSION_DIR / "view_data"

MIN_N = 100          # unweighted respondents per group before a cell is flagged
ALL_EDU = 0
ALL_SECTOR = "ALL"
YEARS = list(range(2009, 2025))  # 2020 kept as an empty row

EDU_SHORT = {
    1: "< High school", 2: "High school", 3: "Some college",
    4: "Associate", 5: "Bachelor's", 6: "Graduate",
}
SECTOR_SHORT = {
    "AGR": "Agriculture", "EXT": "Mining & extraction", "UTL": "Utilities",
    "CON": "Construction", "MFG": "Manufacturing", "WHL": "Wholesale",
    "RET": "Retail", "TRN": "Transport & warehousing", "INF": "Information",
    "FIN": "Finance & real estate", "PRF": "Professional & business",
    "EDU": "Education", "MED": "Health care", "SCA": "Social assistance",
    "ENT": "Leisure & hospitality", "SRV": "Other services",
    "ADM": "Public administration",
}


# --------------------------------------------------------------------------- #
def wquantiles(x: np.ndarray, w: np.ndarray, qs=(0.25, 0.5, 0.75)) -> list[float]:
    """Weighted quantiles: smallest x whose cumulative weight share >= q."""
    order = np.argsort(x, kind="stable")
    xs, cw = x[order], np.cumsum(w[order])
    return [float(xs[min(np.searchsorted(cw, q * cw[-1]), len(xs) - 1)]) for q in qs]


def group_stats(hours: np.ndarray, wage: np.ndarray, w: np.ndarray,
                wage_exact: np.ndarray | None = None) -> dict:
    p25, p50, p75 = wquantiles(wage, w)
    out = {
        "n": int(len(w)),
        "weighted_n": float(w.sum()),
        "mean_hours": float(np.average(hours, weights=w)),
        "median_wage": p50,
        "mean_wage": float(np.average(wage, weights=w)),
        "p25_wage": p25,
        "p75_wage": p75,
        "share_50plus_hours": float(w[hours >= 50].sum() / w.sum()),
    }
    if wage_exact is not None:
        ok = ~np.isnan(wage_exact)
        out["median_wage_exact"] = (wquantiles(wage_exact[ok], w[ok], (0.5,))[0]
                                    if ok.any() else np.nan)
    return out


def summarize(df: pd.DataFrame, keys: list[str], exact: bool = False) -> pd.DataFrame:
    """Weighted stats for immigrants and natives within each group of `keys`,
    returned wide: one row per group, nat_* / imm_* columns plus gaps."""
    rows = []
    groups = df.groupby(keys, sort=True, observed=True) if keys else [((), df)]
    for key, g in groups:
        key = key if isinstance(key, tuple) else (key,)
        row = dict(zip(keys, key))
        for flag, prefix in ((False, "nat"), (True, "imm")):
            s = g[g["immigrant"] == flag]
            if s.empty:
                continue
            stats = group_stats(
                s["WKHP"].to_numpy(np.float64),
                s["hourly_wage_real"].to_numpy(np.float64),
                s["PWGTP"].to_numpy(np.float64),
                s["hourly_wage_real_exact"].to_numpy(np.float64) if exact else None,
            )
            row.update({f"{prefix}_{k}": v for k, v in stats.items()})
        rows.append(row)
    out = pd.DataFrame(rows)
    out["imm_share"] = out["imm_weighted_n"] / (out["imm_weighted_n"] + out["nat_weighted_n"])
    out["hours_gap"] = out["imm_mean_hours"] - out["nat_mean_hours"]          # imm - native
    out["wage_gap"] = out["imm_median_wage"] - out["nat_median_wage"]         # imm - native, $
    out["wage_ratio"] = out["imm_median_wage"] / out["nat_median_wage"]       # imm / native
    out["min_n"] = out[["nat_n", "imm_n"]].min(axis=1).astype(int)
    out["low_sample"] = out["min_n"] < MIN_N
    return out


# --------------------------------------------------------------------------- #
def build_view12() -> pd.DataFrame:
    cols = ["edu_group", "edu_label", "sector_code", "sector_label", "immigrant",
            "WKHP", "hourly_wage_real", "PWGTP"]
    df = pq.read_table(IN_5YR, columns=cols).to_pandas()
    edu_labels = df.drop_duplicates("edu_group").set_index("edu_group")["edu_label"].to_dict()
    sec_labels = df.drop_duplicates("sector_code").set_index("sector_code")["sector_label"].to_dict()

    parts = []
    for keys in ([], ["edu_group"], ["sector_code"], ["edu_group", "sector_code"]):
        t = summarize(df, keys)
        if "edu_group" not in keys:
            t["edu_group"] = ALL_EDU
        if "sector_code" not in keys:
            t["sector_code"] = ALL_SECTOR
        parts.append(t)
    out = pd.concat(parts, ignore_index=True)

    out["edu_group"] = out["edu_group"].astype(int)
    out["edu_label"] = out["edu_group"].map(edu_labels).fillna("All education levels")
    out["edu_short"] = out["edu_group"].map(EDU_SHORT).fillna("All")
    out["sector_label"] = out["sector_code"].map(sec_labels).fillna("All industries")
    out["sector_short"] = out["sector_code"].map(SECTOR_SHORT).fillna("All industries")

    # Rank industries by hours gap within each education filter (largest
    # immigrant-minus-native gap first), for the default dumbbell sort.
    is_sector = out["sector_code"] != ALL_SECTOR
    out["sector_rank_by_hours_gap"] = (
        out[is_sector].groupby("edu_group")["hours_gap"]
        .rank(ascending=False, method="first")).astype("Int64")

    front = ["edu_group", "edu_label", "edu_short", "sector_code", "sector_label",
             "sector_short", "sector_rank_by_hours_gap"]
    out = out[front + [c for c in out.columns if c not in front]]
    return out.sort_values(["edu_group", "sector_code"]).reset_index(drop=True)


def build_view3() -> pd.DataFrame:
    cols = ["YEAR", "immigrant", "WKHP", "hourly_wage_real", "hourly_wage_real_exact", "PWGTP"]
    df = pq.read_table(IN_1YR, columns=cols).to_pandas()
    out = summarize(df, ["YEAR"], exact=True).rename(columns={"YEAR": "year"})
    out["year"] = out["year"].astype(int)
    out = out.set_index("year").reindex(YEARS).reset_index()
    out["data_available"] = out["nat_n"].notna()
    out["imm_weighted_n_millions"] = out["imm_weighted_n"] / 1e6
    front = ["year", "data_available", "imm_share", "imm_weighted_n_millions"]
    return out[front + [c for c in out.columns if c not in front]]


# --------------------------------------------------------------------------- #
def records(df: pd.DataFrame) -> list[dict]:
    """JSON-safe records: NaN/NA -> null, numpy scalars -> Python, floats rounded."""
    out = []
    for rec in df.to_dict(orient="records"):
        clean = {}
        for k, v in rec.items():
            if v is None or (not isinstance(v, str) and pd.isna(v)):
                clean[k] = None
            elif isinstance(v, (bool, np.bool_)):
                clean[k] = bool(v)
            elif isinstance(v, (int, np.integer)):
                clean[k] = int(v)
            elif isinstance(v, (float, np.floating)):
                clean[k] = round(float(v), 4)
            else:
                clean[k] = v
        out.append(clean)
    return out


def main() -> int:
    for p in (IN_5YR, IN_1YR):
        if not p.exists():
            sys.exit(f"missing {p}; run v1/data_processing/clean_pums.py first")
    OUT_DIR.mkdir(exist_ok=True)

    v12 = build_view12()
    v12.to_csv(OUT_DIR / "view1_view2_edu_industry.csv", index=False, float_format="%.4f")
    print(f"view1_view2_edu_industry.csv: {len(v12)} rows "
          f"({(v12['low_sample']).sum()} low-sample cells)")

    v3 = build_view3()
    v3.to_csv(OUT_DIR / "view3_by_year.csv", index=False, float_format="%.4f")
    print(f"view3_by_year.csv: {len(v3)} rows")

    meta = {
        "generated": date.today().isoformat(),
        "source": "ACS PUMS (U.S. Census Bureau); see data_processing/DATA_PROCESSING.md",
        "population": "Civilian employees (COW 1-5) aged 25-64 with positive wage, hours and weeks; "
                      "hourly wage trimmed below $3.625 (nominal) and above the weighted 99th percentile",
        "immigrant_definition": "Foreign born (NATIVITY = 2), including naturalized citizens",
        "weights": "PWGTP; medians are weighted medians",
        "units": {
            "hours": "usual hours worked per week (WKHP)",
            "wage": "hourly wage, real 2024 dollars (CPI-U), weeks worked = interval midpoint (method a)",
            "share": "fraction 0-1",
            "weighted_n": "estimated number of people",
        },
        "min_n": MIN_N,
        "views_1_2": {
            "sample": "ACS 2020-2024 5-year (period average, not 2024 alone)",
            "all_edu_code": ALL_EDU,
            "all_sector_code": ALL_SECTOR,
            "edu_order": [{"edu_group": k, "short": v} for k, v in EDU_SHORT.items()],
            "sector_codes": list(SECTOR_SHORT),
        },
        "view_3": {
            "sample": "ACS 1-year samples 2009-2024; 2020 not released (data_available = false)",
            "median_wage_exact": "2019+ only: median using exact weeks (WKWN), robustness check",
        },
        "columns": {
            "nat_* / imm_*": "native-born / immigrant group statistics",
            "n": "unweighted respondents", "weighted_n": "weighted count",
            "mean_hours": "weighted mean of WKHP",
            "median_wage / mean_wage / p25_wage / p75_wage": "weighted hourly wage statistics",
            "share_50plus_hours": "share usually working 50+ hours a week",
            "imm_share": "immigrants / all employees in the cell",
            "hours_gap": "imm_mean_hours - nat_mean_hours",
            "wage_gap": "imm_median_wage - nat_median_wage",
            "wage_ratio": "imm_median_wage / nat_median_wage",
            "min_n / low_sample": f"smaller group's n; true if below {MIN_N}",
            "sector_rank_by_hours_gap": "1 = largest immigrant-minus-native hours gap within that education filter",
        },
    }
    bundle = {"meta": meta, "view1_view2": records(v12), "view3": records(v3)}
    (OUT_DIR / "view_data.json").write_text(json.dumps(bundle, indent=1), encoding="utf-8")
    print("view_data.json written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
