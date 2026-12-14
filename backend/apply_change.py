"""Incremental change-request processor for late KPI rows and revised incident rules."""

from __future__ import annotations

import argparse
import csv
import json
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from backend.config import (
    BYTES_PER_GB,
    CELLS_CSV,
    DEFAULT_DB_PATH,
    INTERVAL_SECONDS,
    MAINTENANCE_CSV,
    SleepingCellConfig,
)
from backend.incidents import (
    CellOutagePeriod,
    format_ist_timestamp,
    format_utc_timestamp,
    merge_site_incidents,
    parse_utc_timestamp,
)
from backend.normalization import VendorPrbStats
from backend.pipeline import (
    REQUIRED_KPI_COLUMNS,
    _validate_csv_header,
    load_cells_metadata,
    load_maintenance_windows,
)
from backend.sleeping import SleepingCellSuspect
from backend.storage import load_kv, save_kv
from backend.traffic import bytes_to_gb
from backend.workers import analyze_cell_stream


def _serialize_incident(inc) -> dict[str, Any]:
    return {
        "incident_id": inc.incident_id,
        "site_id": inc.site_id,
        "cluster": inc.cluster,
        "vendor": inc.vendor,
        "start_epoch": inc.start_epoch,
        "end_epoch": inc.end_epoch,
        "start_utc": format_utc_timestamp(inc.start_epoch),
        "end_utc": format_utc_timestamp(inc.end_epoch),
        "start_ist": format_ist_timestamp(inc.start_epoch),
        "end_ist": format_ist_timestamp(inc.end_epoch),
        "duration_minutes": inc.duration_minutes,
        "affected_cells": inc.affected_cells,
        "affected_cell_count": inc.affected_cell_count,
        "classification": inc.classification,
        "maintenance_ticket": inc.maintenance_ticket,
        "maintenance_activity": inc.maintenance_activity,
        "classification_reason": inc.classification_reason,
        "evidence": [
            {
                "cell_id": co.cell_id,
                "start_utc": format_utc_timestamp(co.start_epoch),
                "end_utc": format_utc_timestamp(co.end_epoch),
                "start_ist": format_ist_timestamp(co.start_epoch),
                "end_ist": format_ist_timestamp(co.end_epoch),
                "down_intervals": co.down_intervals,
                "duration_minutes": (co.end_epoch - co.start_epoch) // 60,
            }
            for co in inc.cell_outages
        ],
    }


def _serialize_sleeping(sc: SleepingCellSuspect) -> dict[str, Any]:
    return {
        "cell_id": sc.cell_id,
        "site_id": sc.site_id,
        "vendor": sc.vendor,
        "cluster": sc.cluster,
        "start_epoch": sc.start_epoch,
        "end_epoch": sc.end_epoch,
        "start_utc": format_utc_timestamp(sc.start_epoch),
        "end_utc": format_utc_timestamp(sc.end_epoch),
        "start_ist": format_ist_timestamp(sc.start_epoch),
        "end_ist": format_ist_timestamp(sc.end_epoch),
        "silent_duration_minutes": sc.silent_duration_minutes,
        "qualifying_intervals": sc.qualifying_intervals,
        "previous_day_bytes": sc.previous_day_bytes,
        "current_day_bytes": sc.current_day_bytes,
        "traffic_reduction_pct": sc.traffic_reduction_pct,
        "availability_pct": sc.availability_pct,
        "connected_users": sc.connected_users,
        "historical_busy_slots": sc.historical_busy_slots,
        "matched_slots_count": sc.matched_slots_count,
        "current_mean_prb": sc.current_mean_prb,
        "historical_mean_prb": sc.historical_mean_prb,
        "runs": [
            {
                "start_utc": format_utc_timestamp(r.start_epoch),
                "end_utc": format_utc_timestamp(r.end_epoch),
                "start_ist": format_ist_timestamp(r.start_epoch),
                "end_ist": format_ist_timestamp(r.end_epoch),
                "intervals": r.intervals,
                "duration_minutes": r.duration_minutes,
                "previous_day_bytes": r.previous_day_bytes,
                "current_day_bytes": r.current_day_bytes,
                "historical_busy_slots": r.historical_busy_slots,
                "matched_slots": r.matched_slots,
                "current_mean_prb": r.current_mean_prb,
                "historical_mean_prb": r.historical_mean_prb,
                "slot_comparisons": [
                    {**slot, "ts_ist": format_ist_timestamp(slot["ts_epoch"])}
                    for slot in r.slot_comparisons
                ],
            }
            for r in sc.runs
        ],
        "timeline_slots": [
            {**slot, "ts_ist": format_ist_timestamp(slot["ts_epoch"])}
            for slot in sc.timeline_slots
        ],
        "explanation": sc.explanation,
    }


def apply_late_correction(
    late_csv: Path,
    db_path: Path = DEFAULT_DB_PATH,
    cells_csv: Path = CELLS_CSV,
    maintenance_csv: Path = MAINTENANCE_CSV,
    min_down_intervals: int = 3,
    sleeping_cfg: SleepingCellConfig = SleepingCellConfig(),
) -> dict[str, Any]:
    """Incrementally apply late KPI rows and revised incident threshold to persisted SQLite state."""
    if not late_csv.exists():
        raise FileNotFoundError(f"Missing late KPI CSV: {late_csv}")
    if not db_path.exists():
        raise FileNotFoundError(
            f"Persisted analytics DB not found at {db_path}. Run baseline pipeline first."
        )
    if min_down_intervals < 1:
        raise ValueError("min_down_intervals must be >= 1")

    t0 = time.perf_counter()

    cells_meta = load_cells_metadata(cells_csv)
    maintenance_by_site, _ = load_maintenance_windows(maintenance_csv)

    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        has_clean = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='clean_readings'"
        ).fetchone()
        if not has_clean:
            raise RuntimeError(
                "Persisted clean_readings table missing. Rebuild baseline DB once with `python -m backend.pipeline --workers 4`."
            )

        baseline_summary = load_kv(conn, "baseline_summary") or load_kv(conn, "summary")
        baseline_answers = load_kv(conn, "baseline_answers") or load_kv(conn, "answers")
        baseline_stats = load_kv(conn, "baseline_pipeline_stats") or load_kv(
            conn, "pipeline_stats"
        )
        current_summary = load_kv(conn, "summary")
        current_stats = load_kv(conn, "pipeline_stats")
        grid_meta = load_kv(conn, "grid_meta")
        prev_change = load_kv(conn, "change_request", {})

        grid_start_epoch = int(grid_meta["grid_start_epoch"])
        total_slots = int(grid_meta["total_slots"])

        late_rows_received = 0
        new_readings_inserted = 0
        existing_readings_replaced = 0
        stale_or_duplicate_ignored = 0
        inserted_keys: set[tuple[str, int]] = set()
        affected_cells: set[str] = set()
        affected_sites: set[str] = set()
        pre_update_cell_rows: dict[str, list[tuple[int, int, str, int, int]]] = {}

        def snapshot_cell_before_edit(cid: str) -> None:
            if cid not in pre_update_cell_rows:
                rows = conn.execute(
                    """
                    SELECT ts_epoch, dl_bytes_total, prb_util, rrc_conn, avail_sec
                    FROM clean_readings
                    WHERE cell_id = ?
                    ORDER BY ts_epoch ASC
                    """,
                    (cid,),
                ).fetchall()
                pre_update_cell_rows[cid] = [
                    (
                        int(r["ts_epoch"]),
                        int(r["dl_bytes_total"]),
                        r["prb_util"],
                        int(r["rrc_conn"]),
                        int(r["avail_sec"]),
                    )
                    for r in rows
                ]

        with conn:
            with late_csv.open("r", encoding="utf-8", newline="") as fh:
                reader = csv.reader(fh)
                header = next(reader, None)
                col_idx = _validate_csv_header(header, REQUIRED_KPI_COLUMNS, "Late KPI")
                i_seq = col_idx["ingest_seq"]
                i_ts = col_idx["ts"]
                i_cell = col_idx["cell_id"]
                i_bytes = col_idx["dl_bytes_total"]
                i_prb = col_idx["prb_util"]
                i_rrc = col_idx["rrc_conn"]
                i_drop = col_idx.get("drop_calls")
                i_att = col_idx.get("call_attempts")
                i_avail = col_idx["avail_sec"]

                for row in reader:
                    late_rows_received += 1
                    cell_id = row[i_cell].strip()
                    meta = cells_meta.get(cell_id)
                    if meta is None:
                        continue
                    ts_epoch = parse_utc_timestamp(row[i_ts])
                    new_seq = int(row[i_seq])
                    dl_bytes = int(row[i_bytes])
                    prb_raw = row[i_prb].strip()
                    rrc_conn = int(row[i_rrc])
                    drop_calls = (
                        int(row[i_drop]) if i_drop is not None and row[i_drop].strip() else 0
                    )
                    call_attempts = (
                        int(row[i_att]) if i_att is not None and row[i_att].strip() else 0
                    )
                    avail_sec = int(row[i_avail])

                    existing = conn.execute(
                        "SELECT ingest_seq FROM clean_readings WHERE cell_id = ? AND ts_epoch = ?",
                        (cell_id, ts_epoch),
                    ).fetchone()

                    if existing is None:
                        snapshot_cell_before_edit(cell_id)
                        conn.execute(
                            """
                            INSERT INTO clean_readings (
                                cell_id, ts_epoch, ingest_seq, dl_bytes_total,
                                prb_util, rrc_conn, drop_calls, call_attempts, avail_sec
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                cell_id,
                                ts_epoch,
                                new_seq,
                                dl_bytes,
                                prb_raw,
                                rrc_conn,
                                drop_calls,
                                call_attempts,
                                avail_sec,
                            ),
                        )
                        new_readings_inserted += 1
                        inserted_keys.add((cell_id, ts_epoch))
                        affected_cells.add(cell_id)
                        affected_sites.add(meta.site_id)
                    elif new_seq > int(existing["ingest_seq"]):
                        snapshot_cell_before_edit(cell_id)
                        conn.execute(
                            """
                            UPDATE clean_readings
                            SET ingest_seq = ?, dl_bytes_total = ?, prb_util = ?,
                                rrc_conn = ?, drop_calls = ?, call_attempts = ?, avail_sec = ?
                            WHERE cell_id = ? AND ts_epoch = ?
                            """,
                            (
                                new_seq,
                                dl_bytes,
                                prb_raw,
                                rrc_conn,
                                drop_calls,
                                call_attempts,
                                avail_sec,
                                cell_id,
                                ts_epoch,
                            ),
                        )
                        if (cell_id, ts_epoch) not in inserted_keys:
                            existing_readings_replaced += 1
                        affected_cells.add(cell_id)
                        affected_sites.add(meta.site_id)
                    else:
                        stale_or_duplicate_ignored += 1

        # Load current traffic_series for slot-level delta updates
        ts_rows = conn.execute(
            "SELECT * FROM traffic_series ORDER BY slot_idx ASC"
        ).fetchall()
        slot_bytes = [int(r["bytes"]) for r in ts_rows]
        slot_prb_sum = [float(r["prb_sum"]) for r in ts_rows]
        slot_prb_cnt = [int(r["prb_count"]) for r in ts_rows]
        slot_active = [int(r["active_cells"]) for r in ts_rows]
        slot_down = [int(r["down_cells"]) for r in ts_rows]

        cur_meas = current_stats["measurements"]
        total_traffic_bytes = int(current_summary["total_traffic_bytes"])
        total_resets = int(cur_meas["counter_resets"])
        total_actual_active = int(current_summary["actual_active_readings"])
        total_down_intervals = int(cur_meas["down_cell_intervals"])
        total_isolated_down = int(cur_meas["isolated_down_intervals"])
        total_clean_rows = int(cur_meas["clean_readings"]) + new_readings_inserted
        total_empty_prb = int(cur_meas["empty_prb_readings"])

        prev_min_down = int(
            current_stats["configuration"].get("min_down_intervals", 2)
        )

        # Recompute ONLY affected cells
        updated_cell_heatmaps: dict[str, str] = {}
        new_sleeping_suspects: dict[str, Optional[SleepingCellSuspect]] = {}

        with conn:
            for cid in sorted(affected_cells):
                meta = cells_meta[cid]
                m_windows = maintenance_by_site.get(meta.site_id, [])

                old_tb = [0] * total_slots
                old_ps = [0.0] * total_slots
                old_pc = [0] * total_slots
                old_ac = [0] * total_slots
                old_dc = [0] * total_slots
                old_vs = VendorPrbStats(meta.vendor)
                old_res = analyze_cell_stream(
                    cell_meta=meta,
                    rows_iter=pre_update_cell_rows[cid],
                    grid_start_epoch=grid_start_epoch,
                    total_slots=total_slots,
                    maintenance_windows=m_windows,
                    sleeping_cfg=sleeping_cfg,
                    traffic_buckets=old_tb,
                    prb_sum_buckets=old_ps,
                    prb_cnt_buckets=old_pc,
                    active_buckets=old_ac,
                    down_buckets=old_dc,
                    vendor_stats=old_vs,
                    min_down_intervals=prev_min_down,
                )

                new_rows_db = conn.execute(
                    """
                    SELECT ts_epoch, dl_bytes_total, prb_util, rrc_conn, avail_sec
                    FROM clean_readings
                    WHERE cell_id = ?
                    ORDER BY ts_epoch ASC
                    """,
                    (cid,),
                ).fetchall()
                new_rows = [
                    (
                        int(r["ts_epoch"]),
                        int(r["dl_bytes_total"]),
                        r["prb_util"],
                        int(r["rrc_conn"]),
                        int(r["avail_sec"]),
                    )
                    for r in new_rows_db
                ]

                new_tb = [0] * total_slots
                new_ps = [0.0] * total_slots
                new_pc = [0] * total_slots
                new_ac = [0] * total_slots
                new_dc = [0] * total_slots
                new_vs = VendorPrbStats(meta.vendor)
                new_res = analyze_cell_stream(
                    cell_meta=meta,
                    rows_iter=new_rows,
                    grid_start_epoch=grid_start_epoch,
                    total_slots=total_slots,
                    maintenance_windows=m_windows,
                    sleeping_cfg=sleeping_cfg,
                    traffic_buckets=new_tb,
                    prb_sum_buckets=new_ps,
                    prb_cnt_buckets=new_pc,
                    active_buckets=new_ac,
                    down_buckets=new_dc,
                    vendor_stats=new_vs,
                    min_down_intervals=min_down_intervals,
                )

                for i in range(total_slots):
                    slot_bytes[i] += new_tb[i] - old_tb[i]
                    slot_prb_sum[i] += new_ps[i] - old_ps[i]
                    slot_prb_cnt[i] += new_pc[i] - old_pc[i]
                    slot_active[i] += new_ac[i] - old_ac[i]
                    slot_down[i] += new_dc[i] - old_dc[i]

                total_traffic_bytes += new_res["total_bytes"] - old_res["total_bytes"]
                total_resets += new_res["counter_resets"] - old_res["counter_resets"]
                total_actual_active += (
                    new_res["actual_active_readings"]
                    - old_res["actual_active_readings"]
                )
                total_down_intervals += (
                    new_res["down_intervals"] - old_res["down_intervals"]
                )
                total_isolated_down += (
                    new_res["isolated_down_intervals"]
                    - old_res["isolated_down_intervals"]
                )
                total_empty_prb += (
                    new_res["empty_prb_count"] - old_res["empty_prb_count"]
                )

                missing_readings = max(
                    0, new_res["expected_active"] - new_res["actual_active_readings"]
                )
                completeness_pct = (
                    round(
                        (new_res["actual_active_readings"] / new_res["expected_active"])
                        * 100.0,
                        2,
                    )
                    if new_res["expected_active"] > 0
                    else 100.0
                )
                cell_mean_prb = (
                    round(new_res["prb_sum"] / new_res["prb_count"], 2)
                    if new_res["prb_count"] > 0
                    else None
                )
                suspect: Optional[SleepingCellSuspect] = new_res["sleeping_suspect"]
                new_sleeping_suspects[cid] = suspect
                updated_cell_heatmaps[cid] = new_res["heatmap_row"]

                conn.execute(
                    """
                    UPDATE cells SET
                        actual_unique = ?, actual_active_readings = ?, missing_readings = ?,
                        completeness_pct = ?, total_bytes = ?, total_gb = ?,
                        counter_resets = ?, mean_prb = ?, empty_prb_count = ?,
                        down_intervals = ?, isolated_down_intervals = ?,
                        is_sleeping_suspect = ?, heatmap_row = ?
                    WHERE cell_id = ?
                    """,
                    (
                        new_res["actual_unique"],
                        new_res["actual_active_readings"],
                        missing_readings,
                        completeness_pct,
                        new_res["total_bytes"],
                        bytes_to_gb(new_res["total_bytes"]),
                        new_res["counter_resets"],
                        cell_mean_prb,
                        new_res["empty_prb_count"],
                        new_res["down_intervals"],
                        new_res["isolated_down_intervals"],
                        1 if suspect is not None else 0,
                        new_res["heatmap_row"],
                        cid,
                    ),
                )

                conn.execute("DELETE FROM cell_down_runs WHERE cell_id = ?", (cid,))
                conn.executemany(
                    """
                    INSERT INTO cell_down_runs (
                        cell_id, site_id, cluster, vendor,
                        start_epoch, end_epoch, down_intervals
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        (
                            r.cell_id,
                            r.site_id,
                            r.cluster,
                            r.vendor,
                            r.start_epoch,
                            r.end_epoch,
                            r.down_intervals,
                        )
                        for r in new_res["all_down_runs"]
                    ],
                )

                conn.execute("DELETE FROM sleeping_cells WHERE cell_id = ?", (cid,))
                if suspect is not None:
                    sc_dict = _serialize_sleeping(suspect)
                    conn.execute(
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
                        (
                            sc_dict["cell_id"],
                            sc_dict["site_id"],
                            sc_dict["vendor"],
                            sc_dict["cluster"],
                            sc_dict["start_epoch"],
                            sc_dict["end_epoch"],
                            sc_dict["start_utc"],
                            sc_dict["end_utc"],
                            sc_dict["start_ist"],
                            sc_dict["end_ist"],
                            sc_dict["silent_duration_minutes"],
                            sc_dict["qualifying_intervals"],
                            sc_dict["previous_day_bytes"],
                            sc_dict["current_day_bytes"],
                            sc_dict["traffic_reduction_pct"],
                            sc_dict["availability_pct"],
                            sc_dict["connected_users"],
                            sc_dict["historical_busy_slots"],
                            sc_dict["matched_slots_count"],
                            sc_dict["current_mean_prb"],
                            sc_dict["historical_mean_prb"],
                            json.dumps(sc_dict["runs"]),
                            json.dumps(sc_dict["timeline_slots"]),
                            sc_dict["explanation"],
                        ),
                    )

            # Reconstruct network-wide qualifying outages using persisted cell_down_runs
            all_runs_rows = conn.execute(
                """
                SELECT cell_id, site_id, cluster, vendor, start_epoch, end_epoch, down_intervals
                FROM cell_down_runs
                ORDER BY cell_id ASC, start_epoch ASC
                """
            ).fetchall()

            qualifying_outages: list[CellOutagePeriod] = []
            non_qualifying_by_cell: dict[str, list[tuple[int, int]]] = {}
            for r in all_runs_rows:
                if int(r["down_intervals"]) >= min_down_intervals:
                    qualifying_outages.append(
                        CellOutagePeriod(
                            cell_id=r["cell_id"],
                            site_id=r["site_id"],
                            cluster=r["cluster"],
                            vendor=r["vendor"],
                            start_epoch=int(r["start_epoch"]),
                            end_epoch=int(r["end_epoch"]),
                            down_intervals=int(r["down_intervals"]),
                        )
                    )
                else:
                    non_qualifying_by_cell.setdefault(r["cell_id"], []).append(
                        (int(r["start_epoch"]), int(r["end_epoch"]))
                    )

            merged_incidents = merge_site_incidents(
                qualifying_outages, maintenance_by_site
            )

            # Update heatmap outage / non-qualifying down colors for any affected or down-run cell
            cells_with_runs = set(non_qualifying_by_cell) | {
                o.cell_id for o in qualifying_outages
            } | set(updated_cell_heatmaps)

            if cells_with_runs:
                placeholders = ",".join("?" for _ in cells_with_runs)
                hm_rows = conn.execute(
                    f"SELECT cell_id, heatmap_row FROM cells WHERE cell_id IN ({placeholders})",
                    sorted(cells_with_runs),
                ).fetchall()
                hm_map = {
                    r["cell_id"]: list(
                        updated_cell_heatmaps.get(r["cell_id"], r["heatmap_row"])
                    )
                    for r in hm_rows
                }
                for cid, ranges in non_qualifying_by_cell.items():
                    chars = hm_map.get(cid)
                    if chars is None:
                        continue
                    for s_ep, e_ep in ranges:
                        for ep in range(s_ep, e_ep, INTERVAL_SECONDS):
                            s_idx = (ep - grid_start_epoch) // INTERVAL_SECONDS
                            if 0 <= s_idx < total_slots and chars[s_idx] != "D":
                                chars[s_idx] = "P"
                for inc in merged_incidents:
                    code = "B" if inc.classification == "planned" else "R"
                    for co in inc.cell_outages:
                        chars = hm_map.get(co.cell_id)
                        if chars is None:
                            continue
                        for ep in range(co.start_epoch, co.end_epoch, INTERVAL_SECONDS):
                            s_idx = (ep - grid_start_epoch) // INTERVAL_SECONDS
                            if 0 <= s_idx < total_slots and chars[s_idx] != "D":
                                chars[s_idx] = code
                conn.executemany(
                    "UPDATE cells SET heatmap_row = ? WHERE cell_id = ?",
                    [("".join(chars), cid) for cid, chars in hm_map.items()],
                )

            conn.execute("DELETE FROM incidents")
            serialized_incidents = [_serialize_incident(inc) for inc in merged_incidents]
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
                    for inc in serialized_incidents
                ],
            )

            # Update traffic_series table
            for idx in range(total_slots):
                slot_mean_prb = (
                    round(slot_prb_sum[idx] / slot_prb_cnt[idx], 2)
                    if slot_prb_cnt[idx] > 0
                    else None
                )
                conn.execute(
                    """
                    UPDATE traffic_series
                    SET bytes = ?, gb = ?, prb_sum = ?, prb_count = ?,
                        mean_prb = ?, active_cells = ?, down_cells = ?
                    WHERE slot_idx = ?
                    """,
                    (
                        slot_bytes[idx],
                        round(slot_bytes[idx] / BYTES_PER_GB, 4),
                        slot_prb_sum[idx],
                        slot_prb_cnt[idx],
                        slot_mean_prb,
                        slot_active[idx],
                        slot_down[idx],
                        idx,
                    ),
                )

            # Recompute exact global mean PRB and vendor PRB stats from persisted clean_readings + cells
            vendor_rows = conn.execute(
                """
                SELECT
                    c.vendor AS vendor,
                    SUM(CASE WHEN cr.prb_util != '' THEN 1 ELSE 0 END) AS valid_cnt,
                    SUM(CASE WHEN cr.prb_util = '' THEN 1 ELSE 0 END) AS empty_cnt,
                    MIN(CASE WHEN cr.prb_util != '' THEN CAST(cr.prb_util AS REAL) END) AS raw_min,
                    MAX(CASE WHEN cr.prb_util != '' THEN CAST(cr.prb_util AS REAL) END) AS raw_max,
                    SUM(
                        CASE
                            WHEN cr.prb_util = '' THEN 0.0
                            WHEN c.vendor = 'CHARLIE' THEN CAST(cr.prb_util AS REAL) * 100.0
                            ELSE CAST(cr.prb_util AS REAL)
                        END
                    ) AS norm_sum
                FROM clean_readings cr
                JOIN cells c ON c.cell_id = cr.cell_id
                GROUP BY c.vendor
                """
            ).fetchall()

            total_prb_sum = 0.0
            total_prb_valid = 0
            vendor_norm_report = dict(current_stats["vendor_normalization"])
            for vr in vendor_rows:
                vname = vr["vendor"]
                valid_cnt = int(vr["valid_cnt"] or 0)
                empty_cnt = int(vr["empty_cnt"] or 0)
                norm_sum = float(vr["norm_sum"] or 0.0)
                factor = 100.0 if vname == "CHARLIE" else 1.0
                total_prb_sum += norm_sum
                total_prb_valid += valid_cnt
                raw_min = round(float(vr["raw_min"]), 4) if vr["raw_min"] is not None else None
                raw_max = round(float(vr["raw_max"]), 4) if vr["raw_max"] is not None else None
                vendor_norm_report[vname] = {
                    "factor": factor,
                    "valid_readings": valid_cnt,
                    "empty_readings": empty_cnt,
                    "raw_min": raw_min,
                    "raw_max": raw_max,
                    "normalized_min": round(raw_min * factor, 4) if raw_min is not None else None,
                    "normalized_max": round(raw_max * factor, 4) if raw_max is not None else None,
                    "mean_normalized_prb": round(norm_sum / valid_cnt, 2) if valid_cnt > 0 else None,
                }

            mean_prb_pct = (
                round(total_prb_sum / total_prb_valid, 2) if total_prb_valid > 0 else 0.0
            )

            expected_active = int(current_summary["expected_active_readings"])
            unexpected_missing = max(0, expected_active - total_actual_active)
            completeness_pct = (
                round((total_actual_active / expected_active) * 100.0, 2)
                if expected_active > 0
                else 100.0
            )

            planned_count = sum(
                1 for inc in merged_incidents if inc.classification == "planned"
            )
            unplanned_count = sum(
                1 for inc in merged_incidents if inc.classification == "unplanned"
            )
            unplanned_sorted = sorted(
                (inc for inc in merged_incidents if inc.classification == "unplanned"),
                key=lambda i: (-i.duration_minutes, i.start_epoch, i.site_id),
            )
            longest_unplanned = (
                {
                    "incident_id": unplanned_sorted[0].incident_id,
                    "site_id": unplanned_sorted[0].site_id,
                    "duration_minutes": unplanned_sorted[0].duration_minutes,
                }
                if unplanned_sorted
                else None
            )

            sleeping_id_rows = conn.execute(
                "SELECT cell_id FROM sleeping_cells ORDER BY cell_id ASC"
            ).fetchall()
            sorted_sleeping_ids = [r["cell_id"] for r in sleeping_id_rows]

            revised_traffic_gb = bytes_to_gb(total_traffic_bytes)
            duration_seconds = round(time.perf_counter() - t0, 4)

            revised_summary = {
                **current_summary,
                "total_traffic_bytes": total_traffic_bytes,
                "total_traffic_gb": revised_traffic_gb,
                "mean_prb_pct": mean_prb_pct,
                "data_completeness_pct": completeness_pct,
                "planned_incidents": planned_count,
                "unplanned_incidents": unplanned_count,
                "total_incidents": len(merged_incidents),
                "longest_unplanned_incident": longest_unplanned,
                "sleeping_cell_count": len(sorted_sleeping_ids),
                "sleeping_cell_ids": sorted_sleeping_ids,
                "actual_active_readings": total_actual_active,
                "unexpected_missing_readings": unexpected_missing,
            }

            revised_answers = {
                "A1": baseline_answers["A1"],
                "A2": baseline_answers["A2"],
                "A3": baseline_answers["A3"],
                "A4": baseline_answers["A4"],
                "A5": baseline_answers["A5"],
                "A6": revised_traffic_gb,
                "A7": unplanned_count,
                "change_request_status": "applied",
            }

            revised_stats = {
                **current_stats,
                "measurements": {
                    **cur_meas,
                    "clean_readings": total_clean_rows,
                    "unexpected_missing_readings": unexpected_missing,
                    "counter_resets": total_resets,
                    "empty_prb_readings": total_empty_prb,
                    "down_cell_intervals": total_down_intervals,
                    "isolated_down_intervals": total_isolated_down,
                    "qualifying_cell_outage_periods": len(qualifying_outages),
                    "merged_site_incidents": len(merged_incidents),
                },
                "configuration": {
                    **current_stats["configuration"],
                    "min_down_intervals": min_down_intervals,
                },
                "vendor_normalization": vendor_norm_report,
            }

            applied_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            orig_bytes = int(baseline_summary["total_traffic_bytes"])
            traffic_diff_bytes = total_traffic_bytes - orig_bytes
            traffic_diff_gb = round(traffic_diff_bytes / BYTES_PER_GB, 4)

            change_request_report = {
                "applied": True,
                "applied_at_utc": applied_at,
                "late_file": late_csv.name,
                "reread_original_kpi_csv": False,
                "processing_duration_seconds": duration_seconds,
                "min_down_intervals_before": int(
                    baseline_stats["configuration"].get("min_down_intervals", 2)
                ),
                "min_down_intervals_after": min_down_intervals,
                "late_row_stats": {
                    "late_rows_received": late_rows_received,
                    "new_readings_inserted": new_readings_inserted,
                    "existing_readings_replaced": existing_readings_replaced,
                    "stale_or_duplicate_ignored": stale_or_duplicate_ignored,
                    "affected_cells_count": len(affected_cells),
                    "affected_sites_count": len(affected_sites),
                    "affected_cells": sorted(affected_cells),
                    "affected_sites": sorted(affected_sites),
                    "cumulative_affected_cells_count": len(
                        set(prev_change.get("late_row_stats", {}).get("affected_cells", []))
                        | affected_cells
                    ),
                },
                "original": {
                    "clean_readings": baseline_answers["A1"],
                    "missing_readings": baseline_summary["unexpected_missing_readings"],
                    "total_traffic_bytes": orig_bytes,
                    "total_traffic_gb": baseline_summary["total_traffic_gb"],
                    "mean_prb_pct": baseline_summary["mean_prb_pct"],
                    "planned_incidents": baseline_summary["planned_incidents"],
                    "unplanned_incidents": baseline_summary["unplanned_incidents"],
                    "merged_incidents": baseline_summary["total_incidents"],
                    "qualifying_cell_outages": baseline_stats["measurements"][
                        "qualifying_cell_outage_periods"
                    ],
                },
                "revised": {
                    "clean_readings": total_clean_rows,
                    "missing_readings": unexpected_missing,
                    "total_traffic_bytes": total_traffic_bytes,
                    "total_traffic_gb": revised_traffic_gb,
                    "mean_prb_pct": mean_prb_pct,
                    "planned_incidents": planned_count,
                    "unplanned_incidents": unplanned_count,
                    "merged_incidents": len(merged_incidents),
                    "qualifying_cell_outages": len(qualifying_outages),
                },
                "differences": {
                    "clean_readings_delta": total_clean_rows - int(baseline_answers["A1"]),
                    "missing_readings_delta": unexpected_missing
                    - int(baseline_summary["unexpected_missing_readings"]),
                    "traffic_bytes_delta": traffic_diff_bytes,
                    "traffic_gb_delta": traffic_diff_gb,
                    "planned_incidents_delta": planned_count
                    - int(baseline_summary["planned_incidents"]),
                    "unplanned_incidents_delta": unplanned_count
                    - int(baseline_summary["unplanned_incidents"]),
                    "merged_incidents_delta": len(merged_incidents)
                    - int(baseline_summary["total_incidents"]),
                },
                "answers": revised_answers,
            }

            save_kv(conn, "baseline_summary", baseline_summary)
            save_kv(conn, "baseline_answers", baseline_answers)
            save_kv(conn, "baseline_pipeline_stats", baseline_stats)
            save_kv(conn, "summary", revised_summary)
            save_kv(conn, "answers", revised_answers)
            save_kv(conn, "pipeline_stats", revised_stats)
            save_kv(conn, "change_request", change_request_report)

        return change_request_report
    finally:
        conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Apply incremental late KPI rows and revised incident threshold"
    )
    parser.add_argument(
        "--late-file",
        type=Path,
        required=True,
        help="Path to late KPI CSV (e.g. data/kpi_late.csv)",
    )
    parser.add_argument(
        "--min-down-intervals",
        type=int,
        default=3,
        help="Revised minimum consecutive down intervals (default: 3)",
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=DEFAULT_DB_PATH,
        help="Persisted SQLite analytics DB path",
    )
    parser.add_argument(
        "--cells",
        type=Path,
        default=CELLS_CSV,
        help="Path to cells.csv",
    )
    parser.add_argument(
        "--maintenance",
        type=Path,
        default=MAINTENANCE_CSV,
        help="Path to maintenance.csv",
    )
    args = parser.parse_args()

    report = apply_late_correction(
        late_csv=args.late_file,
        db_path=args.db,
        cells_csv=args.cells,
        maintenance_csv=args.maintenance,
        min_down_intervals=args.min_down_intervals,
    )
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
