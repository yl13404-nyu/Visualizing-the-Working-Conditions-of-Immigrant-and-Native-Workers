"""Data access layer for the dashboard.

Single selections are answered from the pre-aggregated view data produced by
``v1/data_processing/build_view_data.py`` (``v1/view_data/view_data.json``).
Multi-selections (Ctrl-click several education levels or industries) are
computed from the cleaned microdata by :mod:`microdata`, because weighted
medians of a union cannot be derived from the cells' medians.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

ALL_EDU = 0
ALL_SECTOR = "ALL"
VIEW2_HOURS_MAX = 52  # upper limit of the View 2 main hours axis
# Industries whose hours sit far above every other industry (mining: ~45-56 h
# vs <= 45 h). View 2 draws them below a divider on their own axis, and the
# locked View 1 hours axis uses a separate range when one of them is selected.
VIEW2_SEPARATE = ["EXT"]

Row = dict[str, Any]


def _extent(values: list[float | None], pad: float, step: float) -> list[float]:
    """Min/max of the non-null values, padded and rounded outward to ``step``."""
    vals = [v for v in values if v is not None and not math.isnan(v)]
    lo, hi = min(vals) - pad, max(vals) + pad
    return [round(math.floor(lo / step) * step, 4), round(math.ceil(hi / step) * step, 4)]


def _derive(row: Row) -> Row:
    """Add the hours ratio (immigrant / native), used next to the wage ratio."""
    nat, imm = row.get("nat_mean_hours"), row.get("imm_mean_hours")
    row["hours_ratio"] = round(imm / nat, 4) if nat and imm else None
    return row


def _rounded(row: Row) -> Row:
    return {k: round(v, 4) if isinstance(v, float) else v for k, v in row.items()}


class ViewData:
    """In-memory index over ``view_data.json`` plus optional microdata."""

    def __init__(self, path: Path, micro=None):
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
        self._meta: dict[str, Any] = raw["meta"]
        self._cells: dict[tuple[int, str], Row] = {
            (r["edu_group"], r["sector_code"]): _derive(r) for r in raw["view1_view2"]
        }
        self._years: list[Row] = [_derive(r) for r in sorted(raw["view3"], key=lambda r: r["year"])]
        self.edu_codes = [e["edu_group"] for e in self._meta["views_1_2"]["edu_order"]]
        self.sector_codes = list(self._meta["views_1_2"]["sector_codes"])
        self.micro = micro  # microdata.Microdata or None

    # ------------------------------------------------------------------ meta
    def edu_label(self, code: int) -> tuple[str, str]:
        r = self._cells[(code, ALL_SECTOR)]
        return r["edu_label"], r["edu_short"]

    def sector_label(self, code: str) -> tuple[str, str]:
        r = self._cells[(ALL_EDU, code)]
        return r["sector_label"], r["sector_short"]

    def meta(self) -> dict[str, Any]:
        """Metadata plus labels and axis domains for the front end.

        Domains are computed over *every* precomputed filter combination so the
        "lock axes" mode can keep them fixed while the user filters.
        """
        cells = list(self._cells.values())
        years = [r for r in self._years if r["data_available"]]

        edu_labels = [
            {"code": c, "label": self.edu_label(c)[0], "short": self.edu_label(c)[1]}
            for c in [ALL_EDU, *self.edu_codes]
        ]
        sector_labels = [
            {"code": c, "label": self.sector_label(c)[0], "short": self.sector_label(c)[1]}
            for c in [ALL_SECTOR, *self.sector_codes]
        ]

        v1 = [r for r in cells if r["edu_group"] != ALL_EDU and r["sector_code"] not in VIEW2_SEPARATE]
        v1_sep = [r for r in cells if r["edu_group"] != ALL_EDU and r["sector_code"] in VIEW2_SEPARATE]
        v2 = [r for r in cells if r["sector_code"] not in (ALL_SECTOR, *VIEW2_SEPARATE)]
        v2_sep = [r for r in cells if r["sector_code"] in VIEW2_SEPARATE]
        hours = ("nat_mean_hours", "imm_mean_hours")
        wages = ("nat_median_wage", "imm_median_wage")

        return {
            **self._meta,
            "edu_levels": edu_labels,
            "sectors": sector_labels,
            "multi_select": self.micro is not None,
            "domains": {
                # Locked View 1 axes: one hours range for selections without mining,
                # another for selections that include it; one wage range for all.
                "view1_hours": _extent([r[k] for r in v1 for k in hours], 0.2, 1),
                "view1_hours_separate": _extent([r[k] for r in v1_sep for k in hours], 0.2, 1),
                "view1_wage": _extent([r[k] for r in v1 + v1_sep for k in wages], 1, 10),
                # View 2 main axis (all industries except VIEW2_SEPARATE), never
                # beyond VIEW2_HOURS_MAX; separated industries get their own axis.
                "view2_hours": [
                    _extent([r[k] for r in v2 for k in hours], 0.5, 2)[0],
                    min(VIEW2_HOURS_MAX, _extent([r[k] for r in v2 for k in hours], 0.5, 2)[1]),
                ],
                "view2_hours_max": VIEW2_HOURS_MAX,
                "view2_separate": VIEW2_SEPARATE,
                "view2_separate_hours": _extent([r[k] for r in v2_sep for k in hours], 0.5, 2),
                "view3_wage": _extent([r[k] for r in years for k in wages], 1, 2),
                "view3_hours": _extent([r[k] for r in years for k in hours], 0.3, 0.5),
                "years": [self._years[0]["year"], self._years[-1]["year"]],
            },
        }

    # --------------------------------------------------------------- parsing
    def parse_edus(self, raw: str) -> list[int]:
        """'2,3' -> [2, 3]; '' / '0' -> [] (all levels). Raises ValueError."""
        codes = sorted({int(x) for x in raw.split(",") if x.strip()})
        if any(c != ALL_EDU and c not in self.edu_codes for c in codes):
            raise ValueError(f"unknown education level in {raw!r}")
        return [] if not codes or ALL_EDU in codes else codes

    def parse_sectors(self, raw: str) -> list[str]:
        """'MED,RET' -> ['MED', 'RET']; '' / 'ALL' -> [] (all industries)."""
        codes = sorted({x.strip().upper() for x in raw.split(",") if x.strip()},
                       key=lambda c: self.sector_codes.index(c) if c in self.sector_codes else -1)
        if any(c != ALL_SECTOR and c not in self.sector_codes for c in codes):
            raise ValueError(f"unknown industry in {raw!r}")
        return [] if not codes or ALL_SECTOR in codes else codes

    # --------------------------------------------------------------- lookups
    def view1(self, sectors: list[str]) -> list[Row]:
        """Education profile (edu 1-6, ordered) within one or more industries."""
        if len(sectors) <= 1:
            sector = sectors[0] if sectors else ALL_SECTOR
            return [self._cells[(e, sector)] for e in self.edu_codes]

        label = " + ".join(self.sector_label(s)[1] for s in sectors)
        rows = []
        for r in self._micro().by_education(sectors):
            lab, short = self.edu_label(r["edu_group"])
            r.update(edu_label=lab, edu_short=short, sector_code="+".join(sectors),
                     sector_label=label, sector_short=label)
            rows.append(_rounded(_derive(r)))
        return rows

    def view2(self, edus: list[int]) -> list[Row]:
        """Industry dumbbells within one or more education levels, sorted by
        hours gap (immigrant minus native, largest first)."""
        if len(edus) <= 1:
            edu = edus[0] if edus else ALL_EDU
            rows = [self._cells[(edu, s)] for s in self.sector_codes]
        else:
            label = " + ".join(self.edu_label(e)[1] for e in edus)
            rows = []
            for r in self._micro().by_sector(edus):
                lab, short = self.sector_label(r["sector_code"])
                r.update(sector_label=lab, sector_short=short, edu_group="+".join(map(str, edus)),
                         edu_label=label, edu_short=label)
                rows.append(_rounded(_derive(r)))
        return sorted(rows, key=lambda r: r["hours_gap"], reverse=True)

    def view3(self) -> list[Row]:
        """Yearly series 2009-2024; 2020 kept with ``data_available = False``."""
        return self._years

    def _micro(self):
        if self.micro is None:
            raise LookupError(
                "Multi-selection needs cleaned_data/employees_acs5_2020_2024.parquet, "
                "which was not found when the server started."
            )
        return self.micro
