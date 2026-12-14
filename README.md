DGP1.eyJ2IjoxLCJyIjoiMjMxMDE2IiwibiI6IlZpeWFuIERhYnJlIiwicyI6MTc5NzIyNzYwMzkxMSwiYSI6eyJhMSI6IjI3MzAzOSIsImEyIjoiNzQ0NjYuNTUiLCJhMyI6IjIyIiwiYTQiOiI0Mi4wNiIsImE1IjoiTUgxNzQ1LTIsIE1INjQ2OC0zLCBNSDY2MDUtMSwgTUg2OTc2LTMsIE1IODM5My0xLCBNSDkzODQtMiIsImE2IjoiNzQ0NjcuNjciLCJhNyI6IjE5In0sInQiOnsiYTEiOls2MjE3Mzg1LDYyMTkxNDRdLCJhMiI6WzYzMTEzOTEsNjMyNjY2MV0sImEzIjpbNjMzNjk0Myw2MzM3MTAyXSwiYTQiOls2MzQ0OTUwLDYzNDc1OTldLCJhNSI6WzYzNTgzMjcsNjQ5ODY3Ml0sImE2IjpbNjcwMzgwNyw2NzE0NjcwXSwiYTciOls2NzE4Njg5LDY3MjEwMDldfSwiY3IiOjU1OTAyNTQsImciOjY3MjMwODh9.1emo0qa

# SignalShift — Network Operations Console

SignalShift is an end-to-end telecom Network Operations Centre (NOC) analytics and monitoring console designed to process 5-minute cell KPI streams across 480 cells (160 sites) over 48 hours and answer three core operational questions:

1. **What broke during the observation period?** (Site-level outage incident detection and planned/unplanned maintenance classification)
2. **How much traffic did the network carry?** (Cumulative downlink counter delta calculation handling counter resets and missing intervals)
3. **Which cells report themselves as healthy but unexpectedly carry no traffic?** (Explainable Day-2 vs Day-1 time-matched sleeping-cell detection)

---

## Technology Stack

- **Backend**: Python 3.11+, FastAPI, Uvicorn, Pydantic, `csv` module, `multiprocessing` (`spawn`), SQLite
- **Frontend**: React 18, TypeScript, Vite, Tailwind CSS v4, Lucide React, Recharts, HTML5 Canvas (virtualized 480 × 576 matrix)
- **Testing**: Pytest + FastAPI `TestClient`

---

## Architecture

1. **Streaming Ingestion & Partitioning (`backend/pipeline.py`, `backend/workers.py`)**:
   - Loads static inventory (`data/cells.csv`) and maintenance windows (`data/maintenance.csv`).
   - Deterministically partitions sites across `N` worker processes (`site_id -> worker_id`) so all 3 cells of a site always route to the same worker.
   - Streams `data/kpi_5min.csv` row-by-row via Python's `csv.reader` into bounded `multiprocessing.Queue` batches (no `pandas.read_csv`, no full-file list/dict in memory).
   - Each worker maintains a single disk-backed SQLite staging partition (`PRIMARY KEY (cell_id, ts_epoch)`) using `ON CONFLICT DO UPDATE ... WHERE excluded.ingest_seq > staging.ingest_seq` to deduplicate on the fly while preserving late arrivals (including exact 2-hour / 24-interval boundary arrivals).
2. **Chronological Per-Cell Analytics (`backend/traffic.py`, `backend/normalization.py`, `backend/incidents.py`, `backend/sleeping.py`)**:
   - Workers stream rows from SQLite in `(cell_id, ts_epoch)` order, computing cumulative byte deltas, counter resets, vendor-normalized PRB utilization, consecutive down-cell runs, and time-matched sleeping-cell runs.
   - Main process merges qualifying cell outages per site using half-open intervals `[start, end)` (strictly overlapping `next_start < cur_end`, preserving transitive overlaps without merging adjacent touching endpoints) and classifies against IST-to-UTC maintenance windows.
3. **Persistence & API (`backend/storage.py`, `backend/main.py`, `backend/api/`)**:
   - Processed results persist to `output/signalshift.db` (SQLite).
   - FastAPI serves REST endpoints enforcing `"handover_ref": "NOC-3160"` on every JSON response.
4. **Operations Console (`frontend/src/`)**:
   - Five interactive views (`Network Overview`, `Incident Explorer`, `Cell Health Map`, `Sleeping Cells`, `Pipeline Diagnostics`) with global UTC/IST timezone switching.

---

## Input File Placement

Place the unmodified CSV datasets inside the `data/` directory (ignored by Git):

- `data/kpi_5min.csv`
- `data/cells.csv`
- `data/maintenance.csv`

Do **not** commit CSV datasets or generated `.db` files to Git.

---

## Installation Instructions

### 1. Python Backend Environment

```bash
python -m venv .venv
```

Activate the virtual environment:

- **Windows (PowerShell)**:
  ```powershell
  .\.venv\Scripts\Activate.ps1
  ```
- **macOS / Linux**:
  ```bash
  source .venv/bin/activate
  ```

Install backend dependencies:

```bash
pip install -r requirements.txt
```

### 2. Frontend Dependencies

```bash
cd frontend
npm install
cd ..
```

---

## Pipeline Execution Commands

Run the streaming pipeline with 1 or 4 worker processes (writes `output/signalshift.db`):

```bash
python -m backend.pipeline --workers 1
python -m backend.pipeline --workers 4
```

Run the 1-worker vs 4-worker parity & throughput benchmark:

```bash
python -m backend.pipeline --benchmark
```

### Measured Benchmark Results

Benchmark scope: end-to-end streaming CSV ingestion, deduplication, chronological per-cell analytics, site incident merging, sleeping-cell detection, and SQLite staging (excludes frontend rendering), measured with `time.perf_counter()` on `data/kpi_5min.csv` (278,487 rows):

| Workers | Input Rows | Duration (s) | Throughput (rows/s) | Results Match |
| ---: | ---: | ---: | ---: | :---: |
| 1 | 278,487 | 4.2953 | 64,835.29 | — |
| 4 | 278,487 | 2.1070 | 132,172.28 | `true` |

---

## Backend & Frontend Startup Commands

### Start Backend API (port 8000)

```bash
uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

*(If `output/signalshift.db` is missing on startup and the CSV files exist in `data/`, the backend automatically runs the pipeline once before serving requests.)*

### Start Frontend Console (port 5173)

```bash
cd frontend
npm run dev -- --host 127.0.0.1 --port 5173
```

Open `http://127.0.0.1:5173` in a browser. Vite proxies `/api/*` requests to `http://127.0.0.1:8000`.

### Build Frontend for Production

```bash
cd frontend
npm run build
```

---

## Data Dictionary Discrepancy (PRB Utilization)

- **Claimed in Data Dictionary**: `ALPHA` and `CHARLIE` report PRB percentages (0–100), while `BRAVO` reports a 0–1 ratio.
- **Observed in `data/kpi_5min.csv` (post-deduplication)**:
  - `ALPHA`: raw min `0.0`, raw max **`99.50`** (117,043 valid, 592 empty)
  - `BRAVO`: raw min `0.0`, raw max **`99.50`** (108,852 valid, 548 empty)
  - `CHARLIE`: raw min `0.0`, raw max **`0.995`** (45,795 valid, 209 empty)
- **Applied Normalization**:
  - `ALPHA`: retain raw value (`× 1.0`)
  - `BRAVO`: retain raw value (`× 1.0`)
  - `CHARLIE`: multiply by `100.0` (`× 100.0`)
- Empty PRB readings (`1,349` post-dedup) are excluded from both numerator and denominator, while valid `0.0` readings are included. Global arithmetic mean normalized PRB is **`42.06%`**.

---

## Analytical Methodologies

### Traffic Calculation (R3)
- After deduplicating `(cell_id, ts)` by highest `ingest_seq` and sorting chronologically per cell:
  - First reading: `volume = 0`
  - `current >= previous`: `volume = current - previous`
  - `current < previous`: `volume = current` (counter reset; 83 resets observed)
- Missing intervals preserve the previous valid counter without treating missing intervals as zero. All internal math uses arbitrary-precision integer bytes (`1 GB = 1,000,000,000 bytes`), rounding only final displayed values to 2 decimal places (`74,466.55 GB` / `74,466,545,938,811 bytes`).

### Incident Merging & Maintenance Classification (R4–R6)
- Down interval: `avail_sec == 0` (excluding intervals at/after `decommissioned_at`).
- Isolated single down intervals (`12` total) are discarded from outages and rendered in purple on the Cell Health Map.
- Consecutive down runs of `>= 2` intervals (`52` qualifying cell outage periods) form half-open `[start, end)` intervals where `end = last_down_ts + 300s`.
- Qualifying periods are grouped by `site_id` and merged when strictly overlapping (`next_start < cur_end`), supporting transitive overlaps while never merging adjacent touching endpoints or distinct sites (`28` merged site incidents).
- Maintenance windows from `data/maintenance.csv` are converted from IST (`UTC+05:30`) to UTC. An incident is classified `planned` (`6`) only if a single window for that site fully contains `[incident_start, incident_end)`; partial overlaps or uncovered intervals are `unplanned` (`22`).

### Sleeping-Cell Detection
- Compares Day-2 active slots against the exact time-matched Day-1 slots (`-24h`) for the same cell.
- Candidate Day-2 silent intervals require: `avail_sec == 300`, `volume == 0`, `rrc_conn == 0`, a valid preceding counter, no active maintenance window, and non-decommissioned status.
- Runs require `>= 6` consecutive intervals (30 minutes) with no missing-data gaps, matched Day-1 traffic `>= 100,000,000 bytes`, and `>= 80%` positive-traffic Day-1 slots.
- Multiple qualifying runs per cell are aggregated into one suspect record while preserving run-level evidence (`MH1745-2`, `MH6468-3`, `MH6605-1`, `MH6976-3`, `MH8393-1`, `MH9384-2`).

---

## API Output Contract

Every JSON response returned by the FastAPI backend—including success payloads, empty query results, `404` responses, `422` validation errors, and `500` application errors—returns a JSON object containing the top-level property:

```json
{
  "handover_ref": "NOC-3160",
  "data": { ... }
}
```

- Top-level JSON arrays are never returned.
- Default FastAPI OpenAPI/Swagger JSON endpoints (`/openapi.json`, `/docs`, `/redoc`) are disabled so no JSON route can omit `handover_ref`.

### Endpoints
- `GET /api/health`
- `GET /api/summary`
- `GET /api/answers`
- `GET /api/traffic`
- `GET /api/incidents` (supports `classification`, `vendor`, `cluster`, `site_id`, `search`, `start`, `end`, `sort_by`, `order`)
- `GET /api/incidents/{incident_id}`
- `GET /api/heatmap` (supports `search`, `site`, `vendor`, `cluster`)
- `GET /api/sleeping-cells` (supports `vendor`, `cluster`, `search`)
- `GET /api/cells/{cell_id}`
- `GET /api/pipeline/stats`
- `GET /api/change-request`

---

## Official Change Request (Incremental Backfill & 3-Interval Incident Rule)

### Why Persistent Deduplicated State Is Required
- The baseline pipeline persists all deduplicated winning rows in `clean_readings` (`PRIMARY KEY (cell_id, ts_epoch)`) and per-cell down runs in `cell_down_runs` inside `output/signalshift.db`, alongside immutable `baseline_summary` and `baseline_answers` (`A1–A5`) snapshots.
- **One-Time Migration Note**: Databases generated prior to this change lacked `clean_readings` and `cell_down_runs`; running `python -m backend.pipeline --workers 4` once initializes the persistent baseline state. After that, incremental corrections never re-read `data/kpi_5min.csv`.

### Incremental Processing Rules
- **Beyond-Watermark Backfill**: `data/kpi_late.csv` (`91` rows across `31` cells and `12` sites) is streamed row-by-row inside a SQLite transaction without applying the 2-hour arrival watermark limit.
- **Highest `ingest_seq` Replacement (R1)**: Each `(cell_id, ts_epoch)` is inserted if missing (`66` new readings) or replaced only when `new_ingest_seq > existing_ingest_seq` (`25` replacements); lower or equal `ingest_seq` values are ignored.
- **Traffic Contribution Recalculation**: Only the `31` affected cells are recomputed chronologically from `clean_readings` (preserving counter resets and missing intervals). Network totals update via `revised_total_bytes = original_total_bytes - sum(old_affected) + sum(new_affected)`, yielding **`74,467.67 GB`** (`74,467,670,849,361 bytes`, `+1,124,910,550 bytes`).
- **Three-Interval Incident Rule**: `min_down_intervals=3` is applied across all `480` cells' down runs (`cell_down_runs` for unaffected cells + recomputed runs for affected cells) *before* site-level interval merging and IST-to-UTC maintenance classification, yielding **`25` merged incidents** (`6` planned, **`19` unplanned**).
- **Idempotency**: Re-running the same late file finds `new_ingest_seq <= existing_ingest_seq` for all rows (`0` inserted, `0` replaced, `91` ignored) and preserves identical revised totals.

### Executing & Reproducing Original vs Revised Results

```bash
# 1. Reproduce baseline (A1-A5)
python -m backend.pipeline --workers 4

# 2. Apply incremental change request (A6-A7) without re-reading kpi_5min.csv
python -m backend.apply_change --late-file data/kpi_late.csv --min-down-intervals 3
# (Equivalent: python -m backend.pipeline --apply-late data/kpi_late.csv --min-down-intervals 3)
```

---

## Deployment (Single-Service Render & Docker)

### Architecture
- SignalShift deploys as a single Render Docker web service (`render.yaml`) using a multi-stage `Dockerfile`:
  - **Stage 1 (`node:22-alpine`)**: Runs `npm ci` and `npm run build` in `frontend/` to produce `frontend/dist`.
  - **Stage 2 (`python:3.12-slim`)**: Installs `requirements.txt`, copies `backend/`, `deployment/dashboard.db`, and `frontend/dist`, and serves both `/api/*` and the compiled React SPA through FastAPI + Uvicorn on `0.0.0.0:${PORT:-10000}`.

### Hosted Read-Only Demo vs Local Pipeline Processing
- **Local Development**: Reads raw CSVs (`data/kpi_5min.csv`, `data/kpi_late.csv`, `data/cells.csv`, `data/maintenance.csv`), executes the multiprocessing streaming pipeline and incremental updates, and writes full working state (including `clean_readings`) to `output/signalshift.db`.
- **Hosted Production (`APP_ENV=production`)**: Runs without raw CSVs or pipeline execution on startup, opening the compact, sanitized, read-only snapshot (`SIGNALSHIFT_DB_PATH=/app/deployment/dashboard.db`) via SQLite `?mode=ro` URI mode.

### Regenerating the Sanitized Deployment Snapshot
After running the baseline pipeline and change request locally, regenerate `deployment/dashboard.db` (strips `clean_readings`, `cell_down_runs`, raw CSVs, and local paths, then `VACUUM`s):

```bash
python scripts/create_deployment_snapshot.py
```

### Local Docker Build & Run

```bash
docker build -t signalshift .
docker run --rm -p 10000:10000 -e PORT=10000 signalshift
```

### Production Environment Variables
- `APP_ENV=production` (enables read-only SQLite mode, disables startup CSV processing, restricts CORS, and enforces strict `/api/health` 503 if the snapshot is unavailable)
- `SIGNALSHIFT_DB_PATH=/app/deployment/dashboard.db`
- `PORT` (injected dynamically by Render, defaults to `10000`)

---

## Testing & Independent Verification Instructions

Run the automated Pytest suite (unit tests for R1–R7, sleeping cells, worker failure propagation, multi-worker parity, and API `handover_ref` contract):

```bash
pytest -v
```

Run the independent SQLite window-function verification and sleeping-cell sensitivity audit (streams the raw CSVs into an isolated SQLite database without reusing production analytics code, exiting non-zero on any mismatch):

```bash
python scripts/verify_results.py
```

- Cross-checks all 13 production metrics (`raw_readings`, `clean_readings`, `duplicates_removed`, `unexpected_missing_readings`, `counter_resets`, `total_traffic_bytes`, `total_traffic_gb`, `mean_prb_pct`, `qualifying_cell_outages`, `merged_incidents`, `planned_incidents`, `unplanned_incidents`, `sleeping_cell_ids`).
- Evaluates sleeping-cell sensitivity across `50 / 100 / 250 MB` Day-1 thresholds and `20 / 30 / 45 min` silent durations, confirming the exact 6 suspects (`MH1745-2`, `MH6468-3`, `MH6605-1`, `MH6976-3`, `MH8393-1`, `MH9384-2`) across all 9 combinations.

---

## Assumptions, Limitations & Deliberately Excluded Features

- **Assumptions**: All 480 cells share a uniform 5-minute UTC reporting grid spanning 48 hours (`576` intervals); counter restarts never exceed the counter's value before reset within a single missing-interval span.
- **Limitations**: Live headless browser automation was not executed because neither Chrome remote debugging nor Playwright Chromium is installed in this environment; all API endpoints, Vite proxy routes, and the production TypeScript/Vite build were verified directly.
- **Deliberately Excluded**: User authentication/login screens, Kafka/Redis/external databases, ML-based anomaly models (per transparent baseline requirement), and automated data mutation/re-ingestion UI triggers.
