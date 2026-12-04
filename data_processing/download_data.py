"""Download the raw data for the immigrant vs. native-born work-hours / wage project.

What it downloads (all public, no account or API key needed):

1. ACS PUMS person files (U.S. Census Bureau), national CSV zips
   - 2020-2024 5-year sample          -> Views 1 & 2 (cross-section)
   - 1-year samples 2009-2024, no 2020 -> View 3 (time series)
     (the Census Bureau did not release a standard 2020 1-year PUMS)
   Source: https://www2.census.gov/programs-surveys/acs/data/pums/
2. PUMS data dictionaries for every sample above
   Source: https://www2.census.gov/programs-surveys/acs/tech_docs/pums/data_dict/
3. CPI-U (all items, U.S. city average, NSA, monthly; BLS series CUUR0000SA0)
   from the BLS public API, for converting wages across years into constant
   dollars. Raw JSON -> raw_data/cpi/, monthly + annual averages -> cleaned_data/.
   Source: https://api.bls.gov/publicAPI/v2/timeseries/data/CUUR0000SA0
   (FRED's copy refuses scripted requests; BLS's CPI-U-RS file also blocks
   scripted downloads; get it by hand from
   https://www.bls.gov/cpi/research-series/r-cpi-u-rs-home.htm if wanted.)

Raw files go to raw_data/ untouched. Each person zip is then streamed (never
fully unzipped to disk) and only the columns this project needs are written to
Parquet in preprocessed_data/:

    raw_data/
      pums/                 original zips from Census (~11 GB total)
      dictionaries/         data dictionaries
      cpi/                  raw BLS API responses (JSON)
    preprocessed_data/      acs1_<year>_person.parquet, acs5_2020_2024_person.parquet
    cleaned_data/cpi_u_monthly.csv, cpi_u_annual_avg.csv
    v1/data_processing/logs/download_log.json
                            source URL, size, row count and missing columns per file

Usage (from the project root):

    python v1/data_processing/download_data.py                  # everything
    python v1/data_processing/download_data.py --years 2019 2024 --skip-5yr
    python v1/data_processing/download_data.py --only-5yr
    python v1/data_processing/download_data.py --replicate-weights   # also keep PWGTP1-80
    python v1/data_processing/download_data.py --delete-zips         # drop zips after extraction
    python v1/data_processing/download_data.py --extract-only        # re-extract from existing zips

Downloads resume if interrupted, and finished files are skipped on re-run.
Requires: requests, pyarrow.
"""

from __future__ import annotations

import argparse
import io
import json
import sys
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.csv as pacsv
import pyarrow.parquet as pq
import requests

# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #
ROOT = Path(__file__).resolve().parent.parent.parent  # project root (v1/data_processing/ -> root)
RAW_DIR = ROOT / "raw_data"
DOWNLOAD_DIR = RAW_DIR / "pums"
DICT_DIR = RAW_DIR / "dictionaries"
CPI_DIR = RAW_DIR / "cpi"
EXTRACT_DIR = ROOT / "preprocessed_data"
LOG_PATH = Path(__file__).resolve().parent / "logs" / "download_log.json"

PUMS_BASE = "https://www2.census.gov/programs-surveys/acs/data/pums"
DICT_BASE = "https://www2.census.gov/programs-surveys/acs/tech_docs/pums/data_dict"
BLS_API = "https://api.bls.gov/publicAPI/v2/timeseries/data"
BLS_CPI_SERIES = "CUUR0000SA0"  # CPI-U, U.S. city average, all items, NSA
CPI_FIRST_YEAR, CPI_LAST_YEAR = 2005, datetime.now().year
CPI_OUT_DIR = ROOT / "cleaned_data"

ONE_YEAR_YEARS = [y for y in range(2009, 2025) if y != 2020]
FIVE_YEAR = (2020, 2024)

# Generic client name; no personal details are sent.
HEADERS = {"User-Agent": "acs-pums-course-project-downloader/1.0 (python-requests)"}
CHUNK = 1 << 20  # 1 MiB

# Columns kept from the person file. Columns that do not exist in a given year
# (e.g. WKWN before 2019, WKW from 2019 on, RELP vs RELSHIPP) are skipped and
# recorded in download_log.json.
# State code is ST in older files and STATE in recent ones (e.g. 2020-2024 5-year).
ID_COLS = ["SERIALNO", "SPORDER", "ST", "STATE", "REGION", "DIVISION"]
WEIGHT_COLS = ["PWGTP"]
# Relationship / group-quarters flag was REL (early years), then RELP, then RELSHIPP.
DEMO_COLS = ["AGEP", "SEX", "RAC1P", "HISP", "REL", "RELP", "RELSHIPP"]
IMMIGRATION_COLS = ["NATIVITY", "CIT", "YOEP", "DECADE", "POBP", "ENG"]
EDUCATION_COLS = ["SCHL", "FOD1P"]
WORK_COLS = ["ESR", "COW", "WKHP", "WKW", "WKWN", "WKL", "MIL",
             "INDP", "NAICSP", "OCCP", "SOCP"]
INCOME_COLS = ["WAGP", "PERNP", "ADJINC"]
REPLICATE_WEIGHT_COLS = [f"PWGTP{i}" for i in range(1, 81)]

# Stored as integers; everything else is kept as string so codes keep leading
# zeros (SCHL "01", ST "06") and alphanumeric codes (NAICSP, SOCP) survive.
NUMERIC_COLS = {"SPORDER", "PWGTP", "AGEP", "YOEP", "WKHP", "WKWN",
                "WAGP", "PERNP", "ADJINC", *REPLICATE_WEIGHT_COLS}


def wanted_columns(replicate_weights: bool) -> list[str]:
    cols = (ID_COLS + WEIGHT_COLS + DEMO_COLS + IMMIGRATION_COLS
            + EDUCATION_COLS + WORK_COLS + INCOME_COLS)
    if replicate_weights:
        cols += REPLICATE_WEIGHT_COLS
    return cols


# --------------------------------------------------------------------------- #
# Generic helpers
# --------------------------------------------------------------------------- #
def human(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024 or unit == "TB":
            return f"{n:,.1f} {unit}"
        n /= 1024
    return f"{n:,.1f} TB"


def remote_size(session: requests.Session, url: str) -> int | None:
    """Content-Length of a URL, or None if the file does not exist."""
    r = session.head(url, allow_redirects=True, timeout=60)
    if r.status_code != 200:
        return None
    size = r.headers.get("Content-Length")
    return int(size) if size is not None else -1


def download(session: requests.Session, url: str, dest: Path,
             retries: int = 5) -> int:
    """Download url to dest with resume support. Returns the final size."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    total = remote_size(session, url)
    if total is None:
        raise FileNotFoundError(url)

    if dest.exists() and total > 0 and dest.stat().st_size == total:
        print(f"  already downloaded: {dest.name} ({human(total)})")
        return total

    part = dest.with_suffix(dest.suffix + ".part")
    for attempt in range(1, retries + 1):
        have = part.stat().st_size if part.exists() else 0
        headers = dict(HEADERS)
        if have and total > 0:
            headers["Range"] = f"bytes={have}-"
        try:
            with session.get(url, headers=headers, stream=True,
                             timeout=(30, 300)) as r:
                if r.status_code == 416:  # range past end: file complete
                    break
                r.raise_for_status()
                mode = "ab" if r.status_code == 206 else "wb"
                if mode == "wb":
                    have = 0
                t0, last = time.time(), 0.0
                with open(part, mode) as fh:
                    for block in r.iter_content(CHUNK):
                        fh.write(block)
                        have += len(block)
                        now = time.time()
                        if now - last > 5:
                            pct = f"{have / total:6.1%}" if total > 0 else ""
                            rate = (have / max(now - t0, 1e-6)) if mode == "wb" else 0
                            print(f"    {dest.name}: {human(have)} / {human(total)} "
                                  f"{pct} {human(rate) + '/s' if rate else ''}",
                                  flush=True)
                            last = now
            if total <= 0 or have == total:
                break
            print(f"  incomplete ({human(have)} of {human(total)}), retrying...")
        except (requests.RequestException, OSError) as exc:
            print(f"  attempt {attempt}/{retries} failed: {exc}")
            time.sleep(min(60, 5 * attempt))
    else:
        raise RuntimeError(f"failed to download {url} after {retries} attempts")

    part.replace(dest)
    size = dest.stat().st_size
    if total > 0 and size != total:
        raise RuntimeError(f"size mismatch for {dest}: {size} != {total}")
    print(f"  saved {dest.relative_to(ROOT)} ({human(size)})")
    return size


def load_log() -> dict:
    if LOG_PATH.exists():
        return json.loads(LOG_PATH.read_text(encoding="utf-8"))
    return {}


def save_log(log: dict) -> None:
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    LOG_PATH.write_text(json.dumps(log, indent=2, ensure_ascii=False),
                        encoding="utf-8")


# --------------------------------------------------------------------------- #
# Samples
# --------------------------------------------------------------------------- #
def samples(args) -> list[dict]:
    out = []
    if not args.only_5yr:
        for y in args.years:
            if y == 2020:
                print("note: skipping 2020 - no standard 1-year PUMS was released")
                continue
            out.append({
                "key": f"acs1_{y}",
                "zip_url": f"{PUMS_BASE}/{y}/1-Year/csv_pus.zip",
                "zip_path": DOWNLOAD_DIR / f"acs1_{y}_csv_pus.zip",
                "parquet": EXTRACT_DIR / f"acs1_{y}_person.parquet",
                "dict_candidates": dictionary_candidates(str(y), y),
            })
    if not args.skip_5yr:
        a, b = FIVE_YEAR
        out.append({
            "key": f"acs5_{a}_{b}",
            "zip_url": f"{PUMS_BASE}/{b}/5-Year/csv_pus.zip",
            "zip_path": DOWNLOAD_DIR / f"acs5_{a}_{b}_csv_pus.zip",
            "parquet": EXTRACT_DIR / f"acs5_{a}_{b}_person.parquet",
            "dict_candidates": dictionary_candidates(f"{a}-{b}", b),
        })
    return out


def dictionary_candidates(label: str, year: int) -> list[str]:
    """File names to try, best format first. Naming changed over the years."""
    yy = f"{year % 100:02d}"
    names = [f"PUMS_Data_Dictionary_{label}.{ext}" for ext in ("csv", "txt", "pdf")]
    if "-" not in label:
        names += [f"PUMSDataDict{yy}.{ext}" for ext in ("txt", "pdf")]
    return names


def fetch_dictionary(session: requests.Session, sample: dict) -> str | None:
    for name in sample["dict_candidates"]:
        url = f"{DICT_BASE}/{name}"
        dest = DICT_DIR / name
        if dest.exists():
            print(f"  dictionary already present: {name}")
            return name
        if remote_size(session, url) is not None:
            download(session, url, dest)
            return name
    print(f"  WARNING: no data dictionary found for {sample['key']}")
    return None


# --------------------------------------------------------------------------- #
# Extraction: stream CSV out of the zip, keep needed columns, write Parquet
# --------------------------------------------------------------------------- #
def to_type(col: pa.ChunkedArray, typ: pa.DataType) -> pa.ChunkedArray:
    """Trim text; blank -> null; cast numeric columns to int64."""
    col = pc.utf8_trim_whitespace(col)
    col = pc.if_else(pc.equal(col, ""), pa.scalar(None, pa.string()), col)
    return col if typ == pa.string() else pc.cast(col, typ)


def extract(sample: dict, cols_wanted: list[str]) -> dict:
    zpath, out = sample["zip_path"], sample["parquet"]
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".parquet.part")

    with zipfile.ZipFile(zpath) as zf:
        members = sorted(n for n in zf.namelist() if n.lower().endswith(".csv"))
        if not members:
            raise RuntimeError(f"no CSV inside {zpath}")

        # Header of the first member decides which wanted columns exist.
        with zf.open(members[0]) as fh:
            header = io.TextIOWrapper(fh, encoding="latin-1").readline()
        actual = [c.strip().strip('"') for c in header.strip().split(",")]
        upper_to_actual = {c.upper(): c for c in actual}
        present = [c for c in cols_wanted if c in upper_to_actual]
        missing = [c for c in cols_wanted if c not in upper_to_actual]

        schema = pa.schema([
            (c, pa.int64() if c in NUMERIC_COLS else pa.string()) for c in present
        ])
        # Everything is read as text first: some years mark missing numbers
        # with a blank space (e.g. YOEP in 2014), which a direct int parse rejects.
        convert = pacsv.ConvertOptions(
            include_columns=[upper_to_actual[c] for c in present],
            column_types={upper_to_actual[c]: pa.string() for c in present},
            strings_can_be_null=True,
        )
        read_opts = pacsv.ReadOptions(block_size=64 << 20)

        rows = 0
        writer = pq.ParquetWriter(tmp, schema, compression="zstd")
        try:
            for name in members:
                print(f"  extracting {name} ...", flush=True)
                with zf.open(name) as fh:
                    reader = pacsv.open_csv(fh, read_options=read_opts,
                                            convert_options=convert)
                    for batch in reader:
                        table = pa.Table.from_batches([batch])
                        table = table.rename_columns(
                            [c.upper() for c in table.column_names]
                        ).select(present)
                        table = pa.Table.from_arrays(
                            [to_type(table[c], schema.field(c).type) for c in present],
                            schema=schema)
                        writer.write_table(table)
                        rows += table.num_rows
        finally:
            writer.close()

    tmp.replace(out)
    print(f"  wrote {out.relative_to(ROOT)}: {rows:,} rows, {len(present)} columns, "
          f"{human(out.stat().st_size)}")
    if missing:
        print(f"  columns not in this sample: {', '.join(missing)}")
    return {"rows": rows, "columns": present, "missing_columns": missing,
            "csv_members": members}


# --------------------------------------------------------------------------- #
# CPI
# --------------------------------------------------------------------------- #
def fetch_cpi(session: requests.Session) -> dict:
    """CPI-U monthly values from the BLS public API (no key needed).

    Unregistered API calls return at most 10 years each, so the range is
    requested in windows. Raw JSON responses are kept in raw_data/cpi/; the
    monthly table and annual averages go to cleaned_data/.
    """
    CPI_DIR.mkdir(parents=True, exist_ok=True)
    print(f"CPI-U (BLS series {BLS_CPI_SERIES})")
    rows: list[tuple[int, int, float]] = []
    for start in range(CPI_FIRST_YEAR, CPI_LAST_YEAR + 1, 10):
        end = min(start + 9, CPI_LAST_YEAR)
        url = f"{BLS_API}/{BLS_CPI_SERIES}?startyear={start}&endyear={end}"
        raw_path = CPI_DIR / f"bls_{BLS_CPI_SERIES}_{start}_{end}.json"
        for attempt in range(1, 4):
            try:
                r = session.get(url, timeout=(30, 120))
                r.raise_for_status()
                payload = r.json()
                if payload.get("status") != "REQUEST_SUCCEEDED":
                    raise RuntimeError(f"BLS API: {payload.get('message')}")
                break
            except (requests.RequestException, ValueError, RuntimeError) as exc:
                print(f"  attempt {attempt}/3 failed: {exc}")
                if attempt == 3:
                    raise
                time.sleep(10 * attempt)
        raw_path.write_text(json.dumps(payload, indent=1), encoding="utf-8")
        for d in payload["Results"]["series"][0]["data"]:
            if d["period"].startswith("M") and d["period"] != "M13":
                try:
                    value = float(d["value"])
                except ValueError:  # "-" = not published (e.g. Oct 2025)
                    continue
                rows.append((int(d["year"]), int(d["period"][1:]), value))
        print(f"  saved {raw_path.relative_to(ROOT)}")

    CPI_OUT_DIR.mkdir(parents=True, exist_ok=True)
    rows.sort()
    monthly = CPI_OUT_DIR / "cpi_u_monthly.csv"
    with open(monthly, "w", encoding="utf-8") as fh:
        fh.write("year,month,cpi_u\n")
        fh.writelines(f"{y},{m},{v}\n" for y, m, v in rows)
    by_year: dict[int, list[float]] = {}
    for y, _, v in rows:
        by_year.setdefault(y, []).append(v)
    annual = CPI_OUT_DIR / "cpi_u_annual_avg.csv"
    with open(annual, "w", encoding="utf-8") as fh:
        fh.write("year,cpi_u_annual_avg,months\n")
        for y in sorted(by_year):
            vals = by_year[y]
            fh.write(f"{y},{sum(vals) / len(vals):.3f},{len(vals)}\n")
    print(f"  saved {monthly.relative_to(ROOT)} and {annual.relative_to(ROOT)}")
    return {"source": f"{BLS_API}/{BLS_CPI_SERIES}",
            "files": [monthly.name, annual.name]}


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #
def parse_args(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--years", type=int, nargs="+", default=ONE_YEAR_YEARS,
                   help="1-year PUMS years (default 2009-2024 without 2020)")
    p.add_argument("--skip-5yr", action="store_true",
                   help="do not download the 2020-2024 5-year sample")
    p.add_argument("--only-5yr", action="store_true",
                   help="download only the 2020-2024 5-year sample")
    p.add_argument("--replicate-weights", action="store_true",
                   help="also keep the 80 replicate weights PWGTP1-80")
    p.add_argument("--extract-only", action="store_true",
                   help="do not download; re-extract Parquet from existing zips")
    p.add_argument("--download-only", action="store_true",
                   help="download zips and dictionaries but do not extract")
    p.add_argument("--force-extract", action="store_true",
                   help="rebuild Parquet files even if they already exist")
    p.add_argument("--delete-zips", action="store_true",
                   help="delete each zip after its Parquet file is written")
    p.add_argument("--skip-cpi", action="store_true", help="do not fetch CPI")
    return p.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    cols = wanted_columns(args.replicate_weights)
    session = requests.Session()
    session.headers.update(HEADERS)
    log = load_log()
    failures = []

    todo = samples(args)
    if not args.extract_only:
        sizes = {s["key"]: remote_size(session, s["zip_url"]) for s in todo}
        need = sum(v for k, v in sizes.items() if v and v > 0
                   and not (todo_by_key(todo, k)["zip_path"].exists()
                            and todo_by_key(todo, k)["zip_path"].stat().st_size == v))
        print(f"{len(todo)} PUMS samples, about {human(need)} still to download\n")

    for s in todo:
        print(f"[{s['key']}] {s['zip_url']}")
        entry = log.get(s["key"], {})
        try:
            if not args.extract_only:
                entry["zip_bytes"] = download(session, s["zip_url"], s["zip_path"])
                entry["dictionary"] = fetch_dictionary(session, s)
            entry["source_url"] = s["zip_url"]

            if not args.download_only:
                if s["parquet"].exists() and not args.force_extract:
                    print(f"  parquet already present: {s['parquet'].name}")
                elif not s["zip_path"].exists():
                    raise FileNotFoundError(f"zip missing: {s['zip_path']}")
                else:
                    entry.update(extract(s, cols))
                    entry["parquet"] = s["parquet"].relative_to(ROOT).as_posix()
                    entry["extracted_at"] = datetime.now(timezone.utc).isoformat()
                if args.delete_zips and s["parquet"].exists() and s["zip_path"].exists():
                    s["zip_path"].unlink()
                    print(f"  deleted {s['zip_path'].name}")
            log[s["key"]] = entry
            save_log(log)
        except Exception as exc:  # keep going with the other samples
            print(f"  ERROR: {exc}")
            failures.append(s["key"])
        print()

    if not args.skip_cpi and not args.extract_only:
        try:
            log["cpi_u"] = fetch_cpi(session)
            save_log(log)
        except Exception as exc:
            print(f"  ERROR fetching CPI: {exc}")
            failures.append("cpi_u")

    if failures:
        print(f"Finished with errors in: {', '.join(failures)} (re-run to retry)")
        return 1
    print("All done.")
    return 0


def todo_by_key(todo: list[dict], key: str) -> dict:
    return next(s for s in todo if s["key"] == key)


if __name__ == "__main__":
    sys.exit(main())
