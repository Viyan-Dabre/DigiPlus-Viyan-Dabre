"""SQLite storage layer for persisting and querying processed SignalShift analytics."""

from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path
from typing import Any, Optional


def init_analytics_db(db_path: Path) -> sqlite3.Connection:
    """Create a fresh SQLite database for processed analytics results."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if db_path.exists():
        db_path.unlink()

    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        PRAGMA journal_mode=WAL;

        CREATE TABLE summary_kv (
            key TEXT PRIMARY KEY,
            value_json TEXT NOT NULL
        );

        CREATE TABLE clean_readings (
            cell_id TEXT NOT NULL,
            ts_epoch INTEGER NOT NULL,
            ingest_seq INTEGER NOT NULL,
            dl_bytes_total INTEGER NOT NULL,
            prb_util TEXT NOT NULL,
            rrc_conn INTEGER NOT NULL,
            drop_calls INTEGER NOT NULL DEFAULT 0,
            call_attempts INTEGER NOT NULL DEFAULT 0,
            avail_sec INTEGER NOT NULL,
            PRIMARY KEY (cell_id, ts_epoch)
        );

        CREATE INDEX idx_clean_cell_ts ON clean_readings(cell_id, ts_epoch);

        CREATE TABLE cell_down_runs (
            cell_id TEXT NOT NULL,
            site_id TEXT NOT NULL,
            cluster TEXT NOT NULL,
            vendor TEXT NOT NULL,
            start_epoch INTEGER NOT NULL,
            end_epoch INTEGER NOT NULL,
            down_intervals INTEGER NOT NULL
        );

        CREATE INDEX idx_down_runs_cell ON cell_down_runs(cell_id);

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
    return conn


def get_connection(db_path: Path, read_only: bool = False) -> sqlite3.Connection:
    """Open a query connection to the processed SQLite database."""
    if read_only:
        conn = sqlite3.connect(
            f"file:{db_path.resolve()}?mode=ro",
            uri=True,
            check_same_thread=False,
        )
    else:
        conn = sqlite3.connect(str(db_path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def save_kv(conn: sqlite3.Connection, key: str, value: Any) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO summary_kv (key, value_json) VALUES (?, ?)",
        (key, json.dumps(value)),
    )


def load_kv(conn: sqlite3.Connection, key: str, default: Any = None) -> Any:
    row = conn.execute(
        "SELECT value_json FROM summary_kv WHERE key = ?", (key,)
    ).fetchone()
    if row is None:
        return default
    return json.loads(row["value_json"])


def persist_pipeline_results(
    db_path: Path,
    results: dict[str, Any],
    staging_db_paths: Optional[list[Path]] = None,
) -> None:
    """Persist complete pipeline output and deduplicated clean_readings into SQLite atomically."""
    tmp_path = db_path.with_name(f"{db_path.name}.tmp")
    if tmp_path.exists():
        tmp_path.unlink()
    conn = init_analytics_db(tmp_path)
    try:
        with conn:
            for key in (
                "summary",
                "answers",
                "pipeline_stats",
                "grid_meta",
                "maintenance_windows",
                "baseline_summary",
                "baseline_answers",
                "baseline_pipeline_stats",
                "change_request",
            ):
                if key in results:
                    save_kv(conn, key, results[key])

            conn.executemany(
                """
                INSERT INTO cell_down_runs (
                    cell_id, site_id, cluster, vendor,
                    start_epoch, end_epoch, down_intervals
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        r["cell_id"],
                        r["site_id"],
                        r["cluster"],
                        r["vendor"],
                        r["start_epoch"],
                        r["end_epoch"],
                        r["down_intervals"],
                    )
                    for r in results.get("all_down_runs", [])
                ],
            )

            conn.executemany(
                """
                INSERT INTO cells (
                    cell_id, site_id, cluster, vendor, band_mhz, status,
                    decommissioned_at_utc, expected_retired, expected_active,
                    actual_unique, actual_active_readings, missing_readings,
                    completeness_pct, total_bytes, total_gb, counter_resets,
                    mean_prb, empty_prb_count, down_intervals,
                    isolated_down_intervals, is_sleeping_suspect, heatmap_row
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        c["cell_id"],
                        c["site_id"],
                        c["cluster"],
                        c["vendor"],
                        c["band_mhz"],
                        c["status"],
                        c["decommissioned_at_utc"],
                        c["expected_retired"],
                        c["expected_active"],
                        c["actual_unique"],
                        c["actual_active_readings"],
                        c["missing_readings"],
                        c["completeness_pct"],
                        c["total_bytes"],
                        c["total_gb"],
                        c["counter_resets"],
                        c["mean_prb"],
                        c["empty_prb_count"],
                        c["down_intervals"],
                        c["isolated_down_intervals"],
                        1 if c["is_sleeping_suspect"] else 0,
                        c["heatmap_row"],
                    )
                    for c in results["cells"]
                ],
            )

            conn.executemany(
                """
                INSERT INTO traffic_series (
                    slot_idx, ts_epoch, ts_utc, ts_ist, bytes, gb,
                    prb_sum, prb_count, mean_prb, active_cells, down_cells
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        t["slot_idx"],
                        t["ts_epoch"],
                        t["ts_utc"],
                        t["ts_ist"],
                        t["bytes"],
                        t["gb"],
                        t.get("prb_sum", 0.0),
                        t.get("prb_count", 0),
                        t["mean_prb"],
                        t["active_cells"],
                        t["down_cells"],
                    )
                    for t in results["traffic_series"]
                ],
            )

            conn.executemany(
                """
                INSERT INTO incidents (
                    incident_id, site_id, cluster, vendor, start_epoch, end_epoch,
                    start_utc, end_utc, start_ist, end_ist, duration_minutes,
                    affected_cells_json, affected_cell_count, classification,
                    maintenance_ticket, maintenance_activity, classification_reason,
                    evidence_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        inc["incident_id"],
                        inc["site_id"],
                        inc["cluster"],
                        inc["vendor"],
                        inc["start_epoch"],
                        inc["end_epoch"],
                        inc["start_utc"],
                        inc["end_utc"],
                        inc["start_ist"],
                        inc["end_ist"],
                        inc["duration_minutes"],
                        json.dumps(inc["affected_cells"]),
                        inc["affected_cell_count"],
                        inc["classification"],
                        inc["maintenance_ticket"],
                        inc["maintenance_activity"],
                        inc["classification_reason"],
                        json.dumps(inc["evidence"]),
                    )
                    for inc in results["incidents"]
                ],
            )

            conn.executemany(
                """
                INSERT INTO sleeping_cells (
                    cell_id, site_id, vendor, cluster, start_epoch, end_epoch,
                    start_utc, end_utc, start_ist, end_ist,
                    silent_duration_minutes, qualifying_intervals,
                    previous_day_bytes, current_day_bytes, traffic_reduction_pct,
                    availability_pct, connected_users, historical_busy_slots,
                    matched_slots_count, current_mean_prb, historical_mean_prb,
                    runs_json, timeline_slots_json, explanation
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        sc["cell_id"],
                        sc["site_id"],
                        sc["vendor"],
                        sc["cluster"],
                        sc["start_epoch"],
                        sc["end_epoch"],
                        sc["start_utc"],
                        sc["end_utc"],
                        sc["start_ist"],
                        sc["end_ist"],
                        sc["silent_duration_minutes"],
                        sc["qualifying_intervals"],
                        sc["previous_day_bytes"],
                        sc["current_day_bytes"],
                        sc["traffic_reduction_pct"],
                        sc["availability_pct"],
                        sc["connected_users"],
                        sc["historical_busy_slots"],
                        sc["matched_slots_count"],
                        sc["current_mean_prb"],
                        sc["historical_mean_prb"],
                        json.dumps(sc["runs"]),
                        json.dumps(sc["timeline_slots"]),
                        sc["explanation"],
                    )
                    for sc in results["sleeping_cells"]
                ],
            )
        if staging_db_paths:
            for idx, st_path in enumerate(staging_db_paths):
                if st_path.exists():
                    alias = f"st_{idx}"
                    conn.execute(f"ATTACH DATABASE ? AS {alias}", (str(st_path),))
                    with conn:
                        conn.execute(
                            f"""
                            INSERT INTO clean_readings (
                                cell_id, ts_epoch, ingest_seq, dl_bytes_total,
                                prb_util, rrc_conn, drop_calls, call_attempts, avail_sec
                            )
                            SELECT
                                cell_id, ts_epoch, ingest_seq, dl_bytes_total,
                                prb_raw, rrc_conn, drop_calls, call_attempts, avail_sec
                            FROM {alias}.staging
                            """
                        )
                    conn.execute(f"DETACH DATABASE {alias}")
    finally:
        conn.close()
    os.replace(tmp_path, db_path)
