# Work-Hour and Wage Gaps Between Immigrant and Native-Born Employees

Dashboard v1.

An interactive dashboard of three linked views that compare the weekly hours and hourly
wages of immigrant and native-born employees, using ACS PUMS microdata.

- **Backend:** Python + Flask (`backend/`). It serves the front end and a JSON API. Single
  selections come from the pre-aggregated view data. Multi-selections (several education
  levels or industries at once) are computed from the cleaned microdata.
- **Frontend:** D3.js v7 (`frontend/`), plain ES modules, no build step.

## Run

Requirements: Python 3.10 or later, and these files:

- `view_data/view_data.json`, built with `data_processing/build_view_data.py` (both in `v1/`).
- `../cleaned_data/employees_acs5_2020_2024.parquet`, needed only for Ctrl-click
  multi-selection. It is loaded at start-up, which takes about 2 s and about 250 MB of
  memory.

```powershell
pip install -r v1/backend/requirements.txt
```

```powershell
python v1/backend/app.py
```

Then open <http://127.0.0.1:5000>.

Options:

- `--port 5050` and `--host 0.0.0.0` set where the server listens.
- `--data path/to/view_data.json` and `--microdata path/to/file.parquet` point to other data
  files. The environment variables `VIEW_DATA` and `MICRODATA` do the same.
- `--no-microdata` skips loading the microdata. The server starts faster, but multi-selection
  is off.

D3 v7.9.0 is bundled in `frontend/lib/d3.min.js`, under its ISC licence in
`lib/LICENSE-d3.txt`. The dashboard needs no internet access.

## Layout

```
v1/
├── data_processing/   download, clean and aggregate scripts (see DATA_PROCESSING.md)
├── view_data/         pre-aggregated tables read by the backend
├── backend/
│   ├── app.py            Flask app: API routes + static file serving
│   ├── data_service.py   precomputed lookups, selection parsing, axis domains
│   ├── microdata.py      weighted stats for multi-selections (wage-sorted arrays)
│   └── requirements.txt
└── frontend/
    ├── index.html
    ├── css/style.css
    ├── lib/
    │   ├── d3.min.js     d3 v7.9.0 (local copy, no CDN)
    │   └── LICENSE-d3.txt
    └── js/
        ├── main.js       shared selection state (sets), Ctrl-click logic, wiring
        ├── common.js     API client, formatters, series definitions, tooltip
        ├── view1.js      hours and wages by education (two-band dual axis)
        ├── view2.js      hours by industry (dumbbell, sorted by gap, Mining on its own axis)
        └── view3.js      wage/hours series with ratios, immigrant share, year slider, value box
```

## API

| Endpoint | Returns |
|---|---|
| `GET /api/meta` | units, labels, education and industry lists, axis domains |
| `GET /api/view1?sector=MED,RET` | 6 education rows for the union of the listed industries (`ALL` = all) |
| `GET /api/view2?edu=5,6` | 17 industry rows for the union of the listed education levels (0 = all), sorted by hours gap |
| `GET /api/view3` | 16 yearly rows, 2009–2024 (2020 has `data_available: false`) |

Multi-selections use the same weighted-quantile rule as `build_view_data.py`. For a single
selection, the microdata path reproduces the precomputed table to its 4-decimal rounding.

## Example usage

1. **View 1** (2020–2024 5-year sample) shows each education level. Mean weekly hours are in
   the upper band (solid lines, circles, left axis). Median hourly wage is in the lower band
   (dashed lines, squares, right axis). The two bands share one set of gridlines, so a
   line for hours and a line for wages never cross. Such a crossing would only come from the
   chosen axis ranges, not from the data.
2. **View 2** draws one dumbbell per industry. The hollow blue point is native-born and the
   filled orange point is immigrant.
   - Rows are sorted by the hours gap (immigrant − native).
   - A dashed rule marks where the gap changes sign.
   - Mining works far longer hours than every other industry (about 45–56 h vs. at most
     45 h). It sits below a divider on its own axis, so the main axis can zoom in on the
     other 16 industries. That axis is shifted but keeps the same hours per cm, so dumbbell
     lengths stay comparable.
   - The main axis never goes beyond 52 h. A value above that would be pinned to the edge,
     marked ▸ and labelled.
3. **Selecting in Views 1–2:**
   - Click an education level or an industry to filter the other view. Click it again to
     clear the filter.
   - Ctrl-click (⌘-click on a Mac) adds or removes an item, so you can compare, for example,
     *Bachelor's + Graduate* within *Health care + Retail*. The drop-downs then show
     "Multiple (n)".
4. **View 3** (1-year samples 2009–2024) has three panels:
   - The top panel shows median hourly wages and the middle panel shows mean weekly hours.
   - The bottom panel shows the immigrant share of all employees as bars. The selected year's
     bar is darker and labelled.
   - The wage and hours panels each have the native-born line (blue) and the immigrant line (orange) on the left
     axis, and the immigrant ÷ native ratio (grey, ◆) on the right axis. The right-axis
     ticks fall on the same gridlines as the left axis. The **Show immigrant ÷ native ratio**
     checkbox hides or shows the ratio lines, their axes and the parity line.
   - A dotted line marks parity (ratio = 1). All lines are thin and solid.
   - 2020 is hatched because no standard 1-year file was released.
   - **Year slider:** drag the dark year button, click any year, use ◀ Prev / Next ▶, or
     press Play. When the button is focused, ← / → / Home / End also work.
   - **Value box:** shows the exact values for the selected year, the change from the
     previous available year, the immigrant share and count, and both ratios and gaps.
5. **Lock axes across filters** keeps the axes of Views 1–2 fixed for every filter.
   - View 1's hours axis has two fixed ranges: 30–45 h for selections without Mining and
     44–60 h when Mining is selected. One range for everything would flatten the gaps
     between the other industries.
   - A mixed selection (Mining plus other industries) widens the range to fit its data.
   - View 2 already draws Mining on its own axis.

## Encoding notes

- **Colour + fill = nativity.** Native-born is blue (#0072B2) and hollow; immigrant is
  vermillion (#D55E00) and filled. These are the Okabe–Ito colour-blind-safe colours. The
  ratio lines are grey with diamond markers.
- **View 1:** line style and marker shape encode the metric (hours are solid with circles,
  wages are dashed with squares), and band position encodes it as well. No distinction
  depends on colour alone.
- Hollow grey points mark cells with fewer than 100 respondents in either group. A
  multi-selection can never have fewer respondents than its parts.
