"""Flask server for the dashboard "Work-Hour and Wage Gaps Between Immigrant and Native-Born Employees".

Serves the D3 front end (``v1/frontend``) and a small JSON API:

    GET /api/meta                         labels, units, axis domains
    GET /api/view1?sector=<codes>         View 1 rows (education 1-6) for one or more
                                          industries, e.g. sector=MED or sector=MED,RET
    GET /api/view2?edu=<codes>            View 2 rows (17 industries) for one or more
                                          education levels, e.g. edu=6 or edu=5,6
    GET /api/view3                        View 3 yearly series 2009-2024

Single selections come from v1/view_data/view_data.json. Multi-selections are
computed from cleaned_data/employees_acs5_2020_2024.parquet, loaded at start-up.

Run:  python app.py  (then open http://127.0.0.1:5000)
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path

from flask import Flask, abort, jsonify, request, send_from_directory

from data_service import ALL_EDU, ALL_SECTOR, ViewData

V1_DIR = Path(__file__).resolve().parent.parent
PROJECT_DIR = V1_DIR.parent
FRONTEND_DIR = V1_DIR / "frontend"
DEFAULT_DATA = V1_DIR / "view_data" / "view_data.json"
DEFAULT_MICRO = PROJECT_DIR / "cleaned_data" / "employees_acs5_2020_2024.parquet"


def load_microdata(path: Path, data: ViewData):
    """Load the microdata for multi-selection, or return None if unavailable."""
    if not path.exists():
        print(f"[warn] {path} not found: Ctrl-click multi-selection is disabled.")
        return None
    from microdata import Microdata  # imported lazily: needs pyarrow + numpy

    micro = Microdata(path, data.sector_codes, data.meta()["min_n"])
    print(f"Loaded {len(micro):,} employee records for multi-selection "
          f"in {micro.load_seconds:.1f} s")
    return micro


def create_app(data_path: Path | None = None, micro_path: Path | None = None,
               with_micro: bool = True) -> Flask:
    data_path = Path(data_path or os.environ.get("VIEW_DATA", DEFAULT_DATA))
    if not data_path.exists():
        raise FileNotFoundError(
            f"{data_path} not found. Run v1/data_processing/build_view_data.py first "
            "or set the VIEW_DATA environment variable."
        )
    data = ViewData(data_path)
    if with_micro:
        data.micro = load_microdata(Path(micro_path or os.environ.get("MICRODATA", DEFAULT_MICRO)), data)
    app = Flask(__name__, static_folder=None)

    # ------------------------------------------------------------ parameters
    def edus_param() -> list[int]:
        try:
            return data.parse_edus(request.args.get("edu", str(ALL_EDU)))
        except ValueError as exc:
            abort(400, str(exc))

    def sectors_param() -> list[str]:
        try:
            return data.parse_sectors(request.args.get("sector", ALL_SECTOR))
        except ValueError as exc:
            abort(400, str(exc))

    # ------------------------------------------------------------------- API
    @app.get("/api/meta")
    def meta():
        return jsonify(data.meta())

    @app.get("/api/view1")
    def view1():
        sectors = sectors_param()
        return jsonify({"sectors": sectors, "rows": data.view1(sectors)})

    @app.get("/api/view2")
    def view2():
        edus = edus_param()
        return jsonify({"edus": edus, "rows": data.view2(edus)})

    @app.get("/api/view3")
    def view3():
        return jsonify({"rows": data.view3()})

    @app.errorhandler(400)
    def bad_request(err):
        return jsonify({"error": err.description}), 400

    @app.errorhandler(LookupError)
    def unavailable(err):
        return jsonify({"error": str(err)}), 503

    # -------------------------------------------------------------- frontend
    @app.get("/")
    def index():
        return send_from_directory(FRONTEND_DIR, "index.html")

    @app.get("/<path:path>")
    def static_files(path: str):
        return send_from_directory(FRONTEND_DIR, path)

    return app


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=5000)
    parser.add_argument("--data", type=Path, default=None, help="path to view_data.json")
    parser.add_argument("--microdata", type=Path, default=None,
                        help="path to employees_acs5_2020_2024.parquet (for multi-selection)")
    parser.add_argument("--no-microdata", action="store_true",
                        help="skip loading microdata (faster start, no multi-selection)")
    parser.add_argument("--debug", action="store_true")
    args = parser.parse_args()
    create_app(args.data, args.microdata, not args.no_microdata).run(
        host=args.host, port=args.port, debug=args.debug, use_reloader=False)
