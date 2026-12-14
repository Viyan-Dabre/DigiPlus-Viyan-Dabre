"""Create a compact, sanitized, read-only SQLite snapshot for hosted deployment.

Copies only dashboard-approved derived tables and summary_kv keys from
output/signalshift.db into deployment/dashboard.db, excluding raw/staging
readings (clean_readings, cell_down_runs), CSVs, and any local filesystem paths.
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_SRC_DB = BASE_DIR / "output" / "signalshift.db"
DEFAULT_OUT_DB = BASE_DIR / "deployment" / "dashboard.db"

ALLOWED_KV_KEYS = (
    "summary",
    "answers",
    "pipeline_stats",
    "grid_meta",
    "maintenance_windows",
    "baseline_summary",
    "baseline_answers",
    "baseline_pipeline_stats",
    "change_request",
)

FORBIDDEN_PATH_FRAGMENTS = ("C:\\", "c:\\", "/Users/", "ASUS", "Downloads")


def _audit_no_sensitive_paths(payload_str: str, label: str) -> None:
    for frag in FORBIDDEN_PATH_FRAGMENTS:
        if frag in payload_str:
            raise ValueError(
                f"Sanitization audit failed: found {frag!r} in {label}"
            )


def create_snapshot(src_db: Path, out_db: Path) -> dict[str, int]:
    if not src_db.exists():
        raise FileNotFoundError(
            f"Source database not found at {src_db}. Run pipeline & change request first."
        )

    out_db.parent.mkdir(parents=True, exist_ok=True)
    tmp_db = out_db.with_name(f"{out_db.name}.tmp")
    if tmp_db.exists():
        tmp_db.unlink()

    src = sqlite3.connect(f"file:{src_db}?mode=ro", uri=True)
    src.row_factory = sqlite3.Row
    dst = sqlite3.connect(str(tmp_db))

    try:
        dst.executescript(
            """
            PRAGMA journal_mode=DELETE;

            CREATE TABLE summary_kv (
                key TEXT PRIMARY KEY,
                value_json TEXT NOT NULL
            );

            CREATE TABLE cells (
                cell_id TEXT PRIMARY KEY,
                site_id TEXT NOT NULL,
                cluster TEXT NOT NULL,
                vendor TEXT NOT NULL,
                band_mhz INTEGER NOT NULL,
                status TEXT NOT NULL,
                decommissioned_at_utc TEXT,
                expected_retired INTEGER NOT NULL,
                expected_active INTEGER NOT NULL,
                actual_unique INTEGER NOT NULL,
                actual_active_readings INTEGER NOT NULL,
                missing_readings INTEGER NOT NULL,
                completeness_pct REAL NOT NULL,
                total_bytes INTEGER NOT NULL,
                total_gb REAL NOT NULL,
                counter_resets INTEGER NOT NULL,
                mean_prb REAL,
                empty_prb_count INTEGER NOT NULL,
                down_intervals INTEGER NOT NULL,
                isolated_down_intervals INTEGER NOT NULL,
                is_sleeping_suspect INTEGER NOT NULL,
                heatmap_row TEXT NOT NULL
            );

            CREATE TABLE traffic_series (
                slot_idx INTEGER PRIMARY KEY,
                ts_epoch INTEGER NOT NULL,
                ts_utc TEXT NOT NULL,
                ts_ist TEXT NOT NULL,
                bytes INTEGER NOT NULL,
                gb REAL NOT NULL,
                prb_sum REAL NOT NULL DEFAULT 0.0,
                prb_count INTEGER NOT NULL DEFAULT 0,
                mean_prb REAL,
                active_cells INTEGER NOT NULL,
                down_cells INTEGER NOT NULL
            );

            CREATE TABLE incidents (
                incident_id TEXT PRIMARY KEY,
                site_id TEXT NOT NULL,
                cluster TEXT NOT NULL,
                vendor TEXT NOT NULL,
                start_epoch INTEGER NOT NULL,
                end_epoch INTEGER NOT NULL,
                start_utc TEXT NOT NULL,
                end_utc TEXT NOT NULL,
                start_ist TEXT NOT NULL,
                end_ist TEXT NOT NULL,
                duration_minutes INTEGER NOT NULL,
                affected_cells_json TEXT NOT NULL,
                affected_cell_count INTEGER NOT NULL,
                classification TEXT NOT NULL,
                maintenance_ticket TEXT,
                maintenance_activity TEXT,
                classification_reason TEXT NOT NULL,
                evidence_json TEXT NOT NULL
            );

            CREATE TABLE sleeping_cells (
                cell_id TEXT PRIMARY KEY,
                site_id TEXT NOT NULL,
                vendor TEXT NOT NULL,
                cluster TEXT NOT NULL,
                start_epoch INTEGER NOT NULL,
                end_epoch INTEGER NOT NULL,
                start_utc TEXT NOT NULL,
                end_utc TEXT NOT NULL,
                start_ist TEXT NOT NULL,
                end_ist TEXT NOT NULL,
                silent_duration_minutes INTEGER NOT NULL,
                qualifying_intervals INTEGER NOT NULL,
                previous_day_bytes INTEGER NOT NULL,
                current_day_bytes INTEGER NOT NULL,
                traffic_reduction_pct REAL NOT NULL,
                availability_pct REAL NOT NULL,
                connected_users INTEGER NOT NULL,
                historical_busy_slots INTEGER NOT NULL,
                matched_slots_count INTEGER NOT NULL,
                current_mean_prb REAL,
                historical_mean_prb REAL,
                runs_json TEXT NOT NULL,
                timeline_slots_json TEXT NOT NULL,
                explanation TEXT NOT NULL
            );

            CREATE INDEX idx_cells_site ON cells(site_id);
            CREATE INDEX idx_cells_vendor ON cells(vendor);
            CREATE INDEX idx_cells_cluster ON cells(cluster);
            CREATE INDEX idx_incidents_class ON incidents(classification);
            CREATE INDEX idx_incidents_site ON incidents(site_id);
            """
        )

        counts: dict[str, int] = {}

        with dst:
            kv_rows = src.execute(
                f"SELECT key, value_json FROM summary_kv WHERE key IN ({','.join('?' for _ in ALLOWED_KV_KEYS)})",
                ALLOWED_KV_KEYS,
            ).fetchall()
            for r in kv_rows:
                _audit_no_sensitive_paths(r["value_json"], f"summary_kv[{r['key']}]")
            dst.executemany(
                "INSERT INTO summary_kv (key, value_json) VALUES (?, ?)",
                [(r["key"], r["value_json"]) for r in kv_rows],
            )
            counts["summary_kv"] = len(kv_rows)

            cell_rows = src.execute(
                """
                SELECT cell_id, site_id, cluster, vendor, band_mhz, status,
                       decommissioned_at_utc, expected_retired, expected_active,
                       actual_unique, actual_active_readings, missing_readings,
                       completeness_pct, total_bytes, total_gb, counter_resets,
                       mean_prb, empty_prb_count, down_intervals,
                       isolated_down_intervals, is_sleeping_suspect, heatmap_row
                FROM cells
                ORDER BY cell_id ASC
                """
            ).fetchall()
            dst.executemany(
                "INSERT INTO cells VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                [tuple(r) for r in cell_rows],
            )
            counts["cells"] = len(cell_rows)

            ts_rows = src.execute(
                """
                SELECT slot_idx, ts_epoch, ts_utc, ts_ist, bytes, gb,
                       prb_sum, prb_count, mean_prb, active_cells, down_cells
                FROM traffic_series
                ORDER BY slot_idx ASC
                """
            ).fetchall()
            dst.executemany(
                "INSERT INTO traffic_series VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                [tuple(r) for r in ts_rows],
            )
            counts["traffic_series"] = len(ts_rows)

            inc_rows = src.execute(
                """
                SELECT incident_id, site_id, cluster, vendor, start_epoch, end_epoch,
                       start_utc, end_utc, start_ist, end_ist, duration_minutes,
                       affected_cells_json, affected_cell_count, classification,
                       maintenance_ticket, maintenance_activity, classification_reason,
                       evidence_json
                FROM incidents
                ORDER BY start_epoch ASC, incident_id ASC
                """
            ).fetchall()
            dst.executemany(
                "INSERT INTO incidents VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                [tuple(r) for r in inc_rows],
            )
            counts["incidents"] = len(inc_rows)

            sc_rows = src.execute(
                """
                SELECT cell_id, site_id, vendor, cluster, start_epoch, end_epoch,
                       start_utc, end_utc, start_ist, end_ist,
                       silent_duration_minutes, qualifying_intervals,
                       previous_day_bytes, current_day_bytes, traffic_reduction_pct,
                       availability_pct, connected_users, historical_busy_slots,
                       matched_slots_count, current_mean_prb, historical_mean_prb,
                       runs_json, timeline_slots_json, explanation
                FROM sleeping_cells
                ORDER BY cell_id ASC
                """
            ).fetchall()
            dst.executemany(
                "INSERT INTO sleeping_cells VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                [tuple(r) for r in sc_rows],
            )
            counts["sleeping_cells"] = len(sc_rows)

        dst.execute("VACUUM")
    finally:
        src.close()
        dst.close()

    os.replace(tmp_db, out_db)
    counts["size_bytes"] = out_db.stat().st_size
    return counts


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Generate sanitized deployment SQLite snapshot"
    )
    parser.add_argument("--src", type=Path, default=DEFAULT_SRC_DB)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT_DB)
    args = parser.parse_args()

    result = create_snapshot(args.src, args.out)
    print(json.dumps({"snapshot_path": str(args.out), **result}, indent=2))


if __name__ == "__main__":
    main()
