DGP1.eyJ2IjoxLCJyIjoiMjMxMDE2IiwibiI6IlZpeWFuIERhYnJlIiwicyI6MTc5NzIyNzYwMzkxMSwiYSI6eyJhMSI6IjI3MzAzOSIsImEyIjoiNzQ0NjYuNTUiLCJhMyI6IjIyIiwiYTQiOiI0Mi4wNiIsImE1IjoiTUgxNzQ1LTIsIE1INjQ2OC0zLCBNSDY2MDUtMSwgTUg2OTc2LTMsIE1IODM5My0xLCBNSDkzODQtMiIsImE2IjoiNzQ0NjcuNjciLCJhNyI6IjE5In0sInQiOnsiYTEiOls2MjE3Mzg1LDYyMTkxNDRdLCJhMiI6WzYzMTEzOTEsNjMyNjY2MV0sImEzIjpbNjMzNjk0Myw2MzM3MTAyXSwiYTQiOls2MzQ0OTUwLDYzNDc1OTldLCJhNSI6WzYzNTgzMjcsNjQ5ODY3Ml0sImE2IjpbNjcwMzgwNyw2NzE0NjcwXSwiYTciOls2NzE4Njg5LDY3MjEwMDldfSwiY3IiOjU1OTAyNTQsImciOjY3MjMwODh9.1emo0qa

# SignalShift — Network Operations Console

SignalShift is an end-to-end telecom Network Operations Centre (NOC) analytics pipeline and monitoring console. It processes 5-minute performance counters across **480 cells** (**160 sites**) over **48 hours** to answer three operational questions:

1. **What broke?** Site-level outage detection with IST-to-UTC planned maintenance classification.
2. **How much traffic did the network carry?** Chronological cumulative downlink byte accounting with counter-reset and missing-interval handling.
3. **Which cells are silently failing?** Explainable Day-2 vs. Day-1 time-matched sleeping-cell detection.

- **Live Application**: https://signalshift-noc.onrender.com
- **GitHub Repository**: https://github.com/Viyan-Dabre/DigiPlus-Viyan-Dabre
- **Health Check**: https://signalshift-noc.onrender.com/api/health

> **Note on Hosting**: The live demo runs on Render's free tier and may take **50 seconds or longer** to wake from cold start after periods of inactivity.

---

## Quick Start

### 1. Open the Hosted Application
Visit https://signalshift-noc.onrender.com directly (no login or CSV upload required). It serves the precomputed, sanitized production snapshot (`deployment/dashboard.db`).

### 2. Run the Packaged Dashboard Locally (No CSVs Required)

**Windows (PowerShell):**
```powershell
python -m venv .venv
.\.venv\Scripts\pip.exe install -r requirements.txt
cd frontend; npm ci; npm run build; cd ..
$env:APP_ENV="production"
$env:SIGNALSHIFT_DB_PATH="$PWD\deployment\dashboard.db"
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 10000
```

**macOS / Linux:**
```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
(cd frontend && npm ci && npm run build)
APP_ENV=production SIGNALSHIFT_DB_PATH="$(pwd)/deployment/dashboard.db" \
  .venv/bin/uvicorn backend.main:app --host 127.0.0.1 --port 10000
```

Open `http://127.0.0.1:10000`.

### 3. Input Dataset Placement (For Full Local Pipeline)
Raw CSV datasets are excluded from Git via `.gitignore`. To run the streaming pipeline locally, place the unmodified files in `data/`:

- `data/cells.csv`
- `data/maintenance.csv`
- `data/kpi_5min.csv`
- `data/kpi_late.csv`

### 4. Run the Pipeline, Late Correction, Tests, and Benchmarks

**Windows (PowerShell):**
```powershell
# Baseline streaming pipeline (4 workers -> output/signalshift.db)
.\.venv\Scripts\python.exe -m backend.pipeline --workers 4

# Apply incremental change request (late rows + 3-interval outage rule)
.\.venv\Scripts\python.exe -m backend.apply_change --late-file data/kpi_late.csv --min-down-intervals 3

# Run automated test suite
.\.venv\Scripts\python.exe -m pytest -v

# Run 1-vs-4 worker benchmark (use --db to isolate from production output)
.\.venv\Scripts\python.exe -m backend.pipeline --benchmark --db "$env:TEMP\signalshift_bench.db"
```

**macOS / Linux:**
```bash
.venv/bin/python -m backend.pipeline --workers 4
.venv/bin/python -m backend.apply_change --late-file data/kpi_late.csv --min-down-intervals 3
.venv/bin/pytest -v
.venv/bin/python -m backend.pipeline --benchmark --db /tmp/signalshift_bench.db
```

---

## System Architecture

```mermaid
flowchart LR
    CSV["data/kpi_5min.csv (Streamed row-by-row)"] --> Reader["csv.reader + Site Partitioner"]
    Reader -->|"Bounded Queue (by site_id)"| W["Multiprocessing Workers (1 or 4)"]
    W -->|"Upsert highest ingest_seq"| Stage["Per-Worker SQLite Staging"]
    Stage -->|"ORDER BY cell_id, ts_epoch"| Analytics["Traffic, PRB, Outages, Sleeping Cells"]
    Analytics --> DB["output/signalshift.db (clean_readings + derived)"]
    Late["data/kpi_late.csv"] -->|"Incremental backfill"| DB
    DB -->|"Snapshot (deployment/dashboard.db)"| API["FastAPI + Uvicorn"]
    API -->|"/api/* + compiled SPA"| UI["React + TypeScript + Canvas Console"]
```

### Technology Choices & Reliability
- **Streaming & Bounded Memory**: `kpi_5min.csv` is streamed row-by-row with Python's `csv.reader` and dispatched in 500-row batches over bounded `multiprocessing.Queue`s (`maxsize=32`). The raw feed is never loaded into a DataFrame, list, or global dictionary.
- **Deterministic Site Partitioning**: All 3 cells of each `site_id` are assigned to the same `spawn` worker process (`site_idx % workers`), ensuring identical analytical outputs regardless of worker count.
- **Disk-Backed Deduplication**: Each worker deduplicates `(cell_id, ts_epoch)` in its own temporary SQLite partition (`ON CONFLICT DO UPDATE ... WHERE excluded.ingest_seq > staging.ingest_seq`), preserving late arrivals while bounding RAM.
- **Worker Failure Propagation**: Worker exceptions and unexpected exits are detected via bounded queue polling and process exit checks, terminating cleanly rather than returning partial results.

---

## Challenge Results

| ID | Metric | Dataset Scope | Value |
| :--- | :--- | :--- | :--- |
| **A1** | Clean readings after deduplication | Original baseline | `273039` |
| **A2** | Total downlink traffic | Original baseline | `74466.55 GB` |
| **A3** | Unplanned site incidents (`min_down=2`) | Original baseline | `22` |
| **A4** | Mean normalized PRB utilization | Original baseline | `42.06%` |
| **A5** | Sleeping-cell suspects (sorted) | Original baseline | `MH1745-2,MH6468-3,MH6605-1,MH6976-3,MH8393-1,MH9384-2` |
| **A6** | Revised total downlink traffic | Post-change request | `74467.67 GB` |
| **A7** | Revised unplanned site incidents (`min_down=3`) | Post-change request | `19` |

Original baseline answers (`A1–A5`) are stored immutably alongside revised results (`A6–A7`). Sleeping cells (`A5`) are algorithmically identified suspects based on historical traffic baselines rather than externally confirmed field faults.

---

## Data Dictionary Discrepancy

The supplied data dictionary claimed that `ALPHA` and `CHARLIE` report PRB percentages (`0–100`) while `BRAVO` reports a `0–1` ratio. Independent inspection of `data/kpi_5min.csv` (post-deduplication) proved otherwise:

| Vendor | Claimed Unit | Observed Raw Min | Observed Raw Max | Applied Factor | Valid Readings | Empty PRB |
| :--- | :--- | ---: | ---: | :---: | ---: | ---: |
| `ALPHA` | Percentage (0–100) | `0.0` | `99.50` | `× 1.0` | `117,043` | `592` |
| `BRAVO` | Ratio (0–1) | `0.0` | `99.50` | `× 1.0` | `108,852` | `548` |
| `CHARLIE` | Percentage (0–100) | `0.0` | `0.9950` | `× 100.0` | `45,795` | `209` |

- Only `CHARLIE` is multiplied by `100.0`.
- Empty PRB strings (`1,349` post-deduplication) are excluded from both numerator and denominator; valid `0.0` readings are included.

---

## Processing Rules (R1–R7)

- **R1 (Duplicates)**: Keyed by `(cell_id, ts)`. Retains only the row with the highest `ingest_seq` before any metric calculation (`278,487` raw → `273,039` clean, `5,448` duplicates removed).
- **R2 (Late Arrivals)**: Readings arriving up to and including the 2-hour (`7,200 s`) boundary are preserved via disk-backed chronological ordering (`ORDER BY ts_epoch ASC`).
- **R3 (Traffic & Resets)**: Per cell, first reading yields `0` bytes; `current >= previous` yields `current - previous`; `current < previous` counts a counter reset (`83` baseline resets) and yields `current`. Previous valid counters are preserved across missing intervals. Internal math uses integer bytes (`1 GB = 1,000,000,000 bytes`).
- **R4 (Down Cell)**: `avail_sec == 0` is down; `1–299` is partial; `300` is fully available. Missing readings are never treated as outages.
- **R5 (Incident Merging)**: Consecutive down runs of `>= min_down_intervals` (`2` baseline, `3` revised) form half-open `[start, end)` outages (`end = last_down_ts + 300s`). Overlapping runs on the same `site_id` merge (`next_start < cur_end`), supporting transitive overlaps while keeping adjacent touching endpoints (`next_start == cur_end`) separate.
- **R6 (Planned Maintenance)**: `maintenance.csv` IST (`UTC+05:30`) windows are converted to UTC. An incident is `planned` only if a single window for that site satisfies `incident_start >= maint_start AND incident_end <= maint_end`; partial overlaps are `unplanned`.
- **R7 & Decommissioning**: Arithmetic mean PRB across all valid normalized readings (`42.06%`). The `4` decommissioned cells stop expecting readings at `decommissioned_at` (`1,481` retired intervals excluded from missing, outage, and sleeping classifications).

---

## Sleeping-Cell Detection

Compares Day-2 active slots against the exact time-matched Day-1 slots (`-24h`) for the same cell (`backend/sleeping.py`):

- **Per-slot criteria**: `avail_sec == 300`, computed downlink `volume == 0`, `rrc_conn == 0`, valid preceding counter, outside maintenance windows, and not decommissioned.
- **Run & baseline criteria**: `>= 6` consecutive intervals (`30 min`) with zero missing-data gaps inside the run, matched Day-1 traffic `>= 100,000,000 bytes` (`100 MB`), and `>= 80%` of matched Day-1 slots carrying positive traffic.
- **Sensitivity check**: Evaluated across all 9 combinations of `{20, 30, 45 min}` × `{50, 100, 250 MB}` via `scripts/verify_results.py`; every combination returned the exact same `6` suspects (`MH1745-2`, `MH6468-3`, `MH6605-1`, `MH6976-3`, `MH8393-1`, `MH9384-2`).
- **Limitation**: With only 48 hours of data, Day 2 is compared against a single historical day (Day 1).

---

## Official Change Request

The change request introduces `data/kpi_late.csv` (collector backlog arriving >2 hours late) and raises `min_down_intervals` from `2` to `3` globally:

- **Persistent State**: The baseline pipeline persists deduplicated rows in `clean_readings` and down runs in `cell_down_runs` (`output/signalshift.db`). Once initialized, `backend/apply_change.py` never re-reads `data/kpi_5min.csv` (verified by deleting `kpi_5min.csv` in `tests/test_change_request.py`).
- **Backfill Stats**: `91` late rows received → `66` new gap fills inserted, `25` existing readings replaced (`new_ingest_seq > existing_ingest_seq`), `0` ignored, affecting `31` cells across `12` sites.
- **Traffic & Global Incident Update**: Only the `31` affected cells are recomputed chronologically (`revised = original - old_affected + new_affected`), while `min_down_intervals=3` is re-evaluated across all `480` cells via `cell_down_runs` before site-level merging.
- **Idempotency & Replay Parity**: Re-running the same late file yields `0` inserts, `0` replacements, `91` ignored, and identical totals; verified against a full combined CSV replay.

| Metric | Original (`min_down=2`) | Revised (`min_down=3` + late) | Delta |
| :--- | ---: | ---: | ---: |
| Clean readings | `273,039` | `273,105` | `+66` |
| Missing readings | `1,960` | `1,894` | `-66` |
| Total traffic (GB) | `74,466.55` | `74,467.67` | `+1.1249` |
| Minimum down intervals | `2` | `3` | `+1` |
| Merged incidents | `28` | `25` | `-3` |
| Planned incidents | `6` | `6` | `0` |
| Unplanned incidents | `22` | `19` | `-3` |

---

## Performance Benchmarks

Measured with `time.perf_counter()` on `data/kpi_5min.csv` (`278,487` rows) in an isolated temporary database (`--db %TEMP%\signalshift_bench_tmp.db`). Scope includes streaming CSV ingestion, site partitioning, SQLite deduplication, chronological analytics, incident merging, sleeping-cell detection, and SQLite staging (excludes frontend rendering).

- **Environment**: Windows 11 Home (Build 26300), 16 CPU cores, 15,987 MB RAM, Python 3.11.9.

| Workers | Input Rows | Duration (s) | Throughput (rows/s) | Speedup | Results Match |
| ---: | ---: | ---: | ---: | :---: | :---: |
| `1` | `278,487` | `4.9380` | `56,396.72` | `1.00×` | — |
| `4` | `278,487` | `2.2684` | `122,768.03` | `2.18×` | `true` |

---

## Dashboard Features

- **Network Overview**: 6 KPI cards, dynamic **Shift Handover Summary** with one-click clipboard copy, 48-hour traffic area chart, incident classification breakdown, longest unplanned incidents, and sleeping-cell summary.
- **Incident Explorer**: Search by site/cell/ticket, filter by classification/vendor/cluster, sort by start time or duration, inspect cell-level evidence & maintenance reasoning, **View on Heatmap**, and **Export CSV** (UTF-8 BOM + spreadsheet formula-injection protection).
- **Cell Health Map**: Virtualized HTML5 `<canvas>` rendering all `480 × 576` (`276,480`) intervals with 8 semantic state colours, hover tooltips, `Full 48h` / `Day 1` / `Day 2` / focused window controls, reset button, and click-to-inspect cell drilldown.
- **Sleeping Cells**: Suspect list, Day-1 vs. Day-2 comparison charts (with explicit null gaps), run-level inspection, **View on Heatmap**, and **Export CSV**.
- **Pipeline Diagnostics**: Measured vs. configured metrics, `A1–A7` answers, vendor PRB normalization audit, maintenance schedule, and **Change Request Comparison**.
- **Global UTC / IST Toggle**: Synchronizes all timestamps, charts, exports, and heatmap axes across UTC and IST (`+05:30`).

---

## Testing and Validation

- **Automated Regression Suite**: `28 passed, 0 failed` (`pytest -v` in `2.38s`), covering R1–R7, worker crash propagation, multi-worker parity, sleeping cells, incremental backfill, idempotency, full-replay parity, and API contract enforcement.
- **Independent Verification (`scripts/verify_results.py`)**: Streams raw CSVs into an isolated SQLite database using SQL window functions (`ROW_NUMBER()`, `LAG()`, gaps-and-islands) without importing production analytics modules, confirming 100% match across all 13 metrics.
- **JSON Output Contract**: Every API response—including `404`, `405`, `422`, `500` (path-safe), `503`, and disabled docs routes—returns a JSON object with top-level `"handover_ref": "NOC-3160"` (no raw top-level arrays):

```bash
curl -s https://signalshift-noc.onrender.com/api/answers
```
```json
{
  "handover_ref": "NOC-3160",
  "data": {
    "answers": {
      "A1": 273039,
      "A2": 74466.55,
      "A3": 22,
      "A4": 42.06,
      "A5": "MH1745-2,MH6468-3,MH6605-1,MH6976-3,MH8393-1,MH9384-2",
      "A6": 74467.67,
      "A7": 19,
      "change_request_status": "applied"
    }
  }
}
```

Key endpoints: `/api/health`, `/api/summary`, `/api/answers`, `/api/traffic`, `/api/incidents`, `/api/incidents/{incident_id}`, `/api/heatmap`, `/api/sleeping-cells`, `/api/cells/{cell_id}`, `/api/pipeline/stats`, `/api/change-request`.

---

## Deployment

- **Single-Service Architecture**: `Dockerfile` builds `frontend/dist` in `node:22-alpine` (`npm ci && npm run build`) and runs FastAPI + Uvicorn in `python:3.12-slim` on `0.0.0.0:${PORT:-10000}`, serving `/api/*` and the React SPA from one origin (`render.yaml`).
- **Sanitized Snapshot (`deployment/dashboard.db`)**: Generated via `python scripts/create_deployment_snapshot.py` (`737,280` bytes), containing only allowlisted derived tables (`summary_kv`, `cells`, `traffic_series`, `incidents`, `sleeping_cells`) and excluding `clean_readings`, `cell_down_runs`, CSVs, and local paths.
- **Read-Only Hosted Mode**: With `APP_ENV=production` and `SIGNALSHIFT_DB_PATH=/app/deployment/dashboard.db`, FastAPI opens SQLite in `?mode=ro` URI mode, disables startup CSV processing, and returns `503` on `/api/health` if the snapshot is unavailable.
- **Local Docker Run**:
  ```bash
  docker build -t signalshift .
  docker run --rm -p 10000:10000 -e PORT=10000 signalshift
  ```

---

## What Was Cut and Limitations

- **48-Hour Observation & 1-Day Baseline**: Sleeping-cell detection compares Day 2 against a single historical day (Day 1) rather than a multi-week seasonal baseline.
- **Rule-Based Detection & No Root-Cause Diagnosis**: Sleeping-cell detection uses transparent threshold rules (`avail_sec=300`, `volume=0`, `rrc_conn=0`, `>=30 min`, `>=100 MB` & `>=80%` Day-1 activity) without ML models or physical hardware/transport root-cause inference.
- **Read-Only Hosted Snapshot**: The Render deployment serves precomputed derived analytics without a continuous external telecom ingestion stream or public CSV upload endpoint.
- **Free-Tier Cold Starts**: Hosted Render instances spin down after inactivity and require 50+ seconds to wake on the first request.
- **Limited Automated Browser Testing**: Interactive UI flows were verified via TypeScript/Vite builds, live HTTP/proxy checks, and manual inspection rather than a headless Playwright/Chrome DevTools test suite.
