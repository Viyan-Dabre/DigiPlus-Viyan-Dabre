"""Multiprocessing streaming partition workers with disk-backed SQLite staging."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from multiprocessing.queues import Queue
from pathlib import Path
from typing import Any, Optional

from backend.config import INTERVAL_SECONDS, SleepingCellConfig
from backend.incidents import (
    CellOutageDetector,
    CellOutagePeriod,
    MaintenanceWindow,
)
from backend.normalization import VendorPrbStats, normalize_prb
from backend.sleeping import (
    CellSlotObservation,
    SleepingCellSuspect,
    detect_sleeping_cell,
)
from backend.traffic import CellTrafficState


@dataclass(frozen=True)
class CellMeta:
    """Static metadata for one cell from cells.csv."""

    cell_id: str
    site_id: str
    cluster: str
    vendor: str
    band_mhz: int
    status: str
    decommissioned_at_epoch: Optional[int]


def _init_staging_db(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path))
    conn.execute("PRAGMA journal_mode=OFF")
    conn.execute("PRAGMA synchronous=OFF")
    conn.execute("PRAGMA temp_store=MEMORY")
    conn.execute(
        """
        CREATE TABLE staging (
            cell_id TEXT NOT NULL,
            ts_epoch INTEGER NOT NULL,
            ingest_seq INTEGER NOT NULL,
            dl_bytes_total INTEGER NOT NULL,
            prb_raw TEXT NOT NULL,
            rrc_conn INTEGER NOT NULL,
            drop_calls INTEGER NOT NULL DEFAULT 0,
            call_attempts INTEGER NOT NULL DEFAULT 0,
            avail_sec INTEGER NOT NULL,
            PRIMARY KEY (cell_id, ts_epoch)
        )
        """
    )
    return conn


_UPSERT_SQL = """
INSERT INTO staging (
    cell_id, ts_epoch, ingest_seq, dl_bytes_total, prb_raw,
    rrc_conn, drop_calls, call_attempts, avail_sec
) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
ON CONFLICT(cell_id, ts_epoch) DO UPDATE SET
    ingest_seq = excluded.ingest_seq,
    dl_bytes_total = excluded.dl_bytes_total,
    prb_raw = excluded.prb_raw,
    rrc_conn = excluded.rrc_conn,
    drop_calls = excluded.drop_calls,
    call_attempts = excluded.call_attempts,
    avail_sec = excluded.avail_sec
WHERE excluded.ingest_seq > staging.ingest_seq
"""


def analyze_cell_stream(
    cell_meta: CellMeta,
    rows_iter: list[tuple[int, int, str, int, int]],
    grid_start_epoch: int,
    total_slots: int,
    maintenance_windows: list[MaintenanceWindow],
    sleeping_cfg: SleepingCellConfig,
    traffic_buckets: list[int],
    prb_sum_buckets: list[float],
    prb_cnt_buckets: list[int],
    active_buckets: list[int],
    down_buckets: list[int],
    vendor_stats: VendorPrbStats,
    min_down_intervals: int = 2,
) -> dict[str, Any]:
    """Run chronological per-cell analytics over deduplicated rows for one cell."""
    traffic_state = CellTrafficState()
    outage_detector = CellOutageDetector(
        cell_id=cell_meta.cell_id,
        site_id=cell_meta.site_id,
        cluster=cell_meta.cluster,
        vendor=cell_meta.vendor,
        min_down_intervals=min_down_intervals,
    )

    decomm_ep = cell_meta.decommissioned_at_epoch
    observations: list[CellSlotObservation] = []
    heatmap = ["M"] * total_slots

    expected_retired = 0
    for slot_idx in range(total_slots):
        slot_epoch = grid_start_epoch + slot_idx * INTERVAL_SECONDS
        if decomm_ep is not None and slot_epoch >= decomm_ep:
            heatmap[slot_idx] = "D"
            expected_retired += 1
    expected_active = total_slots - expected_retired

    actual_unique = 0
    actual_active_readings = 0
    cell_prb_sum = 0.0
    cell_prb_count = 0
    cell_empty_prb = 0

    for ts_epoch, dl_bytes_total, prb_raw, rrc_conn, avail_sec in rows_iter:
        actual_unique += 1
        slot_idx = (ts_epoch - grid_start_epoch) // INTERVAL_SECONDS

        # Counter state updates across every reading for this cell
        volume_bytes, has_prev, _ = traffic_state.process(dl_bytes_total)

        # PRB normalization & vendor bounds verification
        if prb_raw.strip() == "":
            prb_norm = None
            vendor_stats.update_empty()
            cell_empty_prb += 1
        else:
            raw_float = float(prb_raw)
            prb_norm = normalize_prb(raw_float, cell_meta.vendor)
            assert prb_norm is not None
            vendor_stats.update_valid(raw_float, prb_norm)
            cell_prb_sum += prb_norm
            cell_prb_count += 1

        is_retired = decomm_ep is not None and ts_epoch >= decomm_ep

        if 0 <= slot_idx < total_slots:
            traffic_buckets[slot_idx] += volume_bytes
            if prb_norm is not None:
                prb_sum_buckets[slot_idx] += prb_norm
                prb_cnt_buckets[slot_idx] += 1

            if not is_retired:
                actual_active_readings += 1
                active_buckets[slot_idx] += 1
                if avail_sec == 0:
                    down_buckets[slot_idx] += 1

        if not is_retired:
            outage_detector.process(ts_epoch, avail_sec)
            if 0 <= slot_idx < total_slots:
                if avail_sec == 300:
                    heatmap[slot_idx] = "G"
                elif 1 <= avail_sec <= 299:
                    heatmap[slot_idx] = "T"
                observations.append(
                    CellSlotObservation(
                        slot_idx=slot_idx,
                        ts_epoch=ts_epoch,
                        avail_sec=avail_sec,
                        volume_bytes=volume_bytes,
                        has_prev_counter=has_prev,
                        rrc_conn=rrc_conn,
                        prb_norm=prb_norm,
                    )
                )

    outage_detector.finalize()

    for down_ep in outage_detector.non_qualifying_down_epochs:
        s_idx = (down_ep - grid_start_epoch) // INTERVAL_SECONDS
        if 0 <= s_idx < total_slots and heatmap[s_idx] != "D":
            heatmap[s_idx] = "P"

    day_slots = max(1, total_slots // 2)
    suspect: Optional[SleepingCellSuspect] = None
    if total_slots >= 2:
        suspect = detect_sleeping_cell(
            cell_id=cell_meta.cell_id,
            site_id=cell_meta.site_id,
            vendor=cell_meta.vendor,
            cluster=cell_meta.cluster,
            observations=observations,
            maintenance_windows=maintenance_windows,
            cfg=sleeping_cfg,
            day_slots=day_slots,
        )

    if suspect is not None:
        for run in suspect.runs:
            for sc in run.slot_comparisons:
                s_idx = sc["slot_idx"]
                if 0 <= s_idx < total_slots and heatmap[s_idx] == "G":
                    heatmap[s_idx] = "A"

    return {
        "cell_id": cell_meta.cell_id,
        "site_id": cell_meta.site_id,
        "cluster": cell_meta.cluster,
        "vendor": cell_meta.vendor,
        "band_mhz": cell_meta.band_mhz,
        "status": cell_meta.status,
        "decommissioned_at_epoch": decomm_ep,
        "expected_retired": expected_retired,
        "expected_active": expected_active,
        "actual_unique": actual_unique,
        "actual_active_readings": actual_active_readings,
        "total_bytes": traffic_state.total_bytes,
        "counter_resets": traffic_state.counter_resets,
        "prb_sum": cell_prb_sum,
        "prb_count": cell_prb_count,
        "empty_prb_count": cell_empty_prb,
        "down_intervals": outage_detector.down_intervals_total,
        "isolated_down_intervals": len(outage_detector.isolated_down_epochs),
        "all_down_runs": outage_detector.all_down_runs,
        "qualifying_outages": outage_detector.qualifying_outages,
        "sleeping_suspect": suspect,
        "heatmap_row": "".join(heatmap),
    }


def worker_loop(
    worker_id: int,
    staging_db_path: str,
    assigned_cells: dict[str, CellMeta],
    maintenance_by_site: dict[str, list[MaintenanceWindow]],
    sleeping_cfg: SleepingCellConfig,
    in_queue: Queue,
    meta_queue: Queue,
    ctrl_queue: Queue,
    min_down_intervals: int = 2,
    keep_staging_db: bool = False,
) -> None:
    """Worker process: disk-backed streaming ingestion followed by per-cell chronological analysis."""
    db_file = Path(staging_db_path)
    conn = _init_staging_db(db_file)
    raw_rows = 0
    min_ts: Optional[int] = None
    max_ts: Optional[int] = None

    try:
        conn.execute("BEGIN")
        while True:
            msg_type, payload = in_queue.get()
            if msg_type == "BATCH":
                conn.executemany(_UPSERT_SQL, payload)
                raw_rows += len(payload)
                for row in payload:
                    ts_ep = row[1]
                    if min_ts is None or ts_ep < min_ts:
                        min_ts = ts_ep
                    if max_ts is None or ts_ep > max_ts:
                        max_ts = ts_ep
            elif msg_type == "FLUSH":
                conn.commit()
                break

        cur = conn.execute("SELECT COUNT(*) FROM staging")
        clean_rows = int(cur.fetchone()[0])
        meta_queue.put(("INGESTED", worker_id, raw_rows, clean_rows, min_ts, max_ts))

        ctrl_type, grid_start_epoch, total_slots = ctrl_queue.get()
        if ctrl_type != "ANALYZE":
            return

        traffic_buckets = [0] * total_slots
        prb_sum_buckets = [0.0] * total_slots
        prb_cnt_buckets = [0] * total_slots
        active_buckets = [0] * total_slots
        down_buckets = [0] * total_slots

        vendor_stats = {
            "ALPHA": VendorPrbStats("ALPHA"),
            "BRAVO": VendorPrbStats("BRAVO"),
            "CHARLIE": VendorPrbStats("CHARLIE"),
        }

        cell_summaries: list[dict[str, Any]] = []
        all_down_runs: list[CellOutagePeriod] = []
        qualifying_outages: list[CellOutagePeriod] = []
        sleeping_suspects: list[SleepingCellSuspect] = []
        heatmap_rows: dict[str, str] = {}

        seen_cells: set[str] = set()
        cursor = conn.execute(
            """
            SELECT cell_id, ts_epoch, dl_bytes_total, prb_raw, rrc_conn, avail_sec
            FROM staging
            ORDER BY cell_id ASC, ts_epoch ASC
            """
        )

        current_cell_id: Optional[str] = None
        current_rows: list[tuple[int, int, str, int, int]] = []

        def flush_current_cell() -> None:
            if current_cell_id is None or current_cell_id not in assigned_cells:
                return
            meta = assigned_cells[current_cell_id]
            seen_cells.add(current_cell_id)
            res = analyze_cell_stream(
                cell_meta=meta,
                rows_iter=current_rows,
                grid_start_epoch=grid_start_epoch,
                total_slots=total_slots,
                maintenance_windows=maintenance_by_site.get(meta.site_id, []),
                sleeping_cfg=sleeping_cfg,
                traffic_buckets=traffic_buckets,
                prb_sum_buckets=prb_sum_buckets,
                prb_cnt_buckets=prb_cnt_buckets,
                active_buckets=active_buckets,
                down_buckets=down_buckets,
                vendor_stats=vendor_stats[meta.vendor],
                min_down_intervals=min_down_intervals,
            )
            all_down_runs.extend(res.pop("all_down_runs"))
            qualifying_outages.extend(res.pop("qualifying_outages"))
            suspect = res.pop("sleeping_suspect")
            if suspect is not None:
                sleeping_suspects.append(suspect)
            heatmap_rows[current_cell_id] = res.pop("heatmap_row")
            cell_summaries.append(res)

        for cell_id, ts_epoch, dl_bytes_total, prb_raw, rrc_conn, avail_sec in cursor:
            if cell_id != current_cell_id:
                flush_current_cell()
                current_cell_id = cell_id
                current_rows = []
            current_rows.append((ts_epoch, dl_bytes_total, prb_raw, rrc_conn, avail_sec))
        flush_current_cell()

        # Include any assigned cells that had 0 rows in KPI CSV
        for cell_id in sorted(assigned_cells):
            if cell_id not in seen_cells:
                meta = assigned_cells[cell_id]
                res = analyze_cell_stream(
                    cell_meta=meta,
                    rows_iter=[],
                    grid_start_epoch=grid_start_epoch,
                    total_slots=total_slots,
                    maintenance_windows=maintenance_by_site.get(meta.site_id, []),
                    sleeping_cfg=sleeping_cfg,
                    traffic_buckets=traffic_buckets,
                    prb_sum_buckets=prb_sum_buckets,
                    prb_cnt_buckets=prb_cnt_buckets,
                    active_buckets=active_buckets,
                    down_buckets=down_buckets,
                    vendor_stats=vendor_stats[meta.vendor],
                    min_down_intervals=min_down_intervals,
                )
                all_down_runs.extend(res.pop("all_down_runs"))
                qualifying_outages.extend(res.pop("qualifying_outages"))
                suspect = res.pop("sleeping_suspect")
                if suspect is not None:
                    sleeping_suspects.append(suspect)
                heatmap_rows[cell_id] = res.pop("heatmap_row")
                cell_summaries.append(res)

        meta_queue.put(
            (
                "ANALYZED",
                worker_id,
                {
                    "raw_rows": raw_rows,
                    "clean_rows": clean_rows,
                    "traffic_buckets": traffic_buckets,
                    "prb_sum_buckets": prb_sum_buckets,
                    "prb_cnt_buckets": prb_cnt_buckets,
                    "active_buckets": active_buckets,
                    "down_buckets": down_buckets,
                    "vendor_stats": vendor_stats,
                    "cell_summaries": cell_summaries,
                    "all_down_runs": all_down_runs,
                    "qualifying_outages": qualifying_outages,
                    "sleeping_suspects": sleeping_suspects,
                    "heatmap_rows": heatmap_rows,
                },
            )
        )
    except Exception as exc:
        try:
            meta_queue.put(("ERROR", worker_id, repr(exc)))
        except Exception:
            pass
        raise
    finally:
        conn.close()
        if not keep_staging_db and db_file.exists():
            try:
                db_file.unlink()
            except OSError:
                pass
