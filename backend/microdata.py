"""On-the-fly statistics for multi-selections in Views 1 and 2.

Precomputed cells (view_data.json) cover single selections only. When the
user Ctrl-clicks several education levels or industries, the union's weighted
*median* cannot be derived from the cells' medians, so it is recomputed here
from the cleaned 2020-2024 employee microdata.

The arrays are sorted by hourly wage once at load time. A boolean mask keeps
that order, so every subset is already sorted and a weighted quantile is a
single ``searchsorted`` on the cumulative weights. The quantile rule is the
same as ``wquantiles`` in data_processing/build_view_data.py (smallest wage
whose cumulative weight share >= q), so single selections computed here match
the precomputed table.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import numpy as np
import pyarrow.parquet as pq

COLUMNS = ["edu_group", "sector_code", "immigrant", "WKHP", "hourly_wage_real", "PWGTP"]
QS = (0.25, 0.5, 0.75)


def _group_stats(hours: np.ndarray, wage_sorted: np.ndarray, w: np.ndarray) -> dict[str, float]:
    """Weighted statistics for one group; ``wage_sorted`` must be ascending."""
    if len(w) == 0:
        return {}
    cw = np.cumsum(w)
    total = cw[-1]
    p25, p50, p75 = (
        float(wage_sorted[min(np.searchsorted(cw, q * total), len(cw) - 1)]) for q in QS
    )
    return {
        "n": int(len(w)),
        "weighted_n": float(total),
        "mean_hours": float(np.dot(hours, w) / total),
        "median_wage": p50,
        "mean_wage": float(np.dot(wage_sorted, w) / total),
        "p25_wage": p25,
        "p75_wage": p75,
        "share_50plus_hours": float(w[hours >= 50].sum() / total),
    }


class Microdata:
    """Wage-sorted employee arrays from the 5-year sample."""

    def __init__(self, path: Path, sector_codes: list[str], min_n: int):
        t0 = time.perf_counter()
        table = pq.read_table(path, columns=COLUMNS)
        wage = table["hourly_wage_real"].to_numpy()
        order = np.argsort(wage, kind="stable")

        self.wage = wage[order]
        self.hours = table["WKHP"].to_numpy().astype(np.float64)[order]
        self.w = table["PWGTP"].to_numpy().astype(np.float64)[order]
        self.imm = table["immigrant"].to_numpy(zero_copy_only=False).astype(np.int8)[order]
        self.edu = table["edu_group"].to_numpy().astype(np.int8)[order]

        self.sector_codes = list(sector_codes)
        index = {code: i for i, code in enumerate(self.sector_codes)}
        sectors = table["sector_code"].to_numpy(zero_copy_only=False)
        self.sector = np.array([index[s] for s in sectors], dtype=np.int8)[order]
        self.min_n = min_n
        self.load_seconds = time.perf_counter() - t0

    def __len__(self) -> int:
        return len(self.w)

    # ----------------------------------------------------------------- core
    def _stats_by(self, mask: np.ndarray, key: np.ndarray, n_keys: int) -> list[dict[str, Any]]:
        """Stats per ``key`` value (key = group * 2 + immigrant) within ``mask``.

        Returns one dict per group with nat_* / imm_* fields and the gap
        columns, in the same layout as the precomputed rows.
        """
        idx = np.flatnonzero(mask)                 # ascending wage order
        k = key[idx]
        idx = idx[np.argsort(k, kind="stable")]    # by key, wage order kept within key
        bounds = np.concatenate([[0], np.cumsum(np.bincount(k, minlength=n_keys))])

        out = []
        for g in range(n_keys // 2):
            row: dict[str, Any] = {}
            for flag, prefix in ((0, "nat"), (1, "imm")):
                seg = idx[bounds[2 * g + flag]: bounds[2 * g + flag + 1]]
                stats = _group_stats(self.hours[seg], self.wage[seg], self.w[seg])
                row.update({f"{prefix}_{name}": v for name, v in stats.items()})
            out.append(_add_gaps(row, self.min_n))
        return out

    # ------------------------------------------------------------- queries
    def by_education(self, sectors: list[str]) -> list[dict[str, Any]]:
        """View 1 rows (education 1-6) for the union of ``sectors``."""
        codes = [self.sector_codes.index(s) for s in sectors]
        mask = np.isin(self.sector, codes)
        key = (self.edu.astype(np.int16) - 1) * 2 + self.imm  # edu 1-6 -> groups 0-5
        rows = self._stats_by(mask, key.astype(np.int16), 12)
        for i, row in enumerate(rows):
            row["edu_group"] = i + 1
        return rows

    def by_sector(self, edus: list[int]) -> list[dict[str, Any]]:
        """View 2 rows (one per industry) for the union of education levels ``edus``."""
        mask = np.isin(self.edu, edus)
        key = (self.sector.astype(np.int16) * 2 + self.imm).astype(np.int16)
        rows = self._stats_by(mask, key, 2 * len(self.sector_codes))
        for code, row in zip(self.sector_codes, rows):
            row["sector_code"] = code
        return rows


def _add_gaps(row: dict[str, Any], min_n: int) -> dict[str, Any]:
    if "nat_n" not in row or "imm_n" not in row:
        return row
    row["imm_share"] = row["imm_weighted_n"] / (row["imm_weighted_n"] + row["nat_weighted_n"])
    row["hours_gap"] = row["imm_mean_hours"] - row["nat_mean_hours"]
    row["wage_gap"] = row["imm_median_wage"] - row["nat_median_wage"]
    row["wage_ratio"] = row["imm_median_wage"] / row["nat_median_wage"]
    row["min_n"] = min(row["nat_n"], row["imm_n"])
    row["low_sample"] = row["min_n"] < min_n
    return row
