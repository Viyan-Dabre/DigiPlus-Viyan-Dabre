"""Streaming multiprocessing pipeline and CLI/benchmark runner for SignalShift."""

from __future__ import annotations

import argparse
import csv
import json
import multiprocessing as mp
import queue
import tempfile
import time
from pathlib import Path
from typing import Any, Optional

from backend.config import (
    BYTES_PER_GB,
    INTERVAL_SECONDS,
    PipelineConfig,
)
from backend.incidents import (
    CellOutagePeriod,
    MaintenanceWindow,
    MergedIncident,
    format_ist_timestamp,
    format_utc_timestamp,
    merge_site_incidents,
    parse_ist_to_utc_epoch,
    parse_utc_timestamp,
)
from backend.normalization import (
    DATA_DICTIONARY_DISCREPANCY,
    VENDOR_PRB_FACTORS,
    VendorPrbStats,
)
from backend.sleeping import SleepingCellSuspect
from backend.storage import persist_pipeline_results
from backend.traffic import bytes_to_gb
from backend.workers import CellMeta, worker_loop


REQUIRED_CELLS_COLUMNS = {
    "cell_id",
    "site_id",
    "cluster",
    "vendor",
    "band_mhz",
    "status",
    "decommissioned_at",
}
REQUIRED_MAINTENANCE_COLUMNS = {
    "ticket",
    "site_id",
    "activity",
    "start_ist",
    "end_ist",
}
REQUIRED_KPI_COLUMNS = {
    "ingest_seq",
    "ts",
    "cell_id",
    "dl_bytes_total",
    "prb_util",
    "rrc_conn",
    "avail_sec",
}


def _validate_csv_header(
    fieldnames: Optional[list[str]], required: set[str], label: str
) -> dict[str, int]:
    if not fieldnames:
        raise ValueError(f"{label} CSV is empty or missing a header row.")
    col_idx = {name.strip(): idx for idx, name in enumerate(fieldnames)}
    missing = sorted(required - set(col_idx))
    if missing:
        raise ValueError(
            f"{label} CSV is missing required columns: {', '.join(missing)}"
        )
    return col_idx


def _put_to_worker(
    in_queue: mp.Queue, proc: mp.Process, wid: int, msg: Any
) -> None:
    while True:
        try:
            in_queue.put(msg, timeout=0.5)
            return
        except queue.Full:
            if not proc.is_alive():
                raise RuntimeError(
                    f"Worker {wid} terminated unexpectedly (exitcode={proc.exitcode}) during streaming."
                )


def _recv_worker_messages(
    meta_queue: mp.Queue,
    processes: list[mp.Process],
    expected_type: str,
) -> list[tuple]:
    received: list[tuple] = []
    expected_count = len(processes)
    while len(received) < expected_count:
        try:
            msg = meta_queue.get(timeout=0.5)
        except queue.Empty:
            for wid, proc in enumerate(processes):
                if not proc.is_alive() and proc.exitcode not in (0, None):
                    raise RuntimeError(
                        f"Worker {wid} crashed unexpectedly with exit code {proc.exitcode}."
                    )
            continue

        msg_type = msg[0]
        if msg_type == "ERROR":
            _, wid, err_msg = msg
            raise RuntimeError(f"Worker {wid} failed: {err_msg}")
        if msg_type != expected_type:
            raise RuntimeError(
                f"Unexpected worker message {msg_type!r}; expected {expected_type!r}."
            )
        received.append(msg)
    return received


def load_cells_metadata(cells_csv: Path) -> dict[str, CellMeta]:
    """Load cell inventory and decommission metadata from cells.csv."""
    if not cells_csv.exists():
        raise FileNotFoundError(f"Missing cells metadata CSV: {cells_csv}")
    cells: dict[str, CellMeta] = {}
    with cells_csv.open("r", encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        _validate_csv_header(
            list(reader.fieldnames) if reader.fieldnames else None,
            REQUIRED_CELLS_COLUMNS,
            "cells",
        )
        for row in reader:
            decomm_str = (row.get("decommissioned_at") or "").strip()
            decomm_ep = parse_utc_timestamp(decomm_str) if decomm_str else None
            cell_id = row["cell_id"].strip()
            cells[cell_id] = CellMeta(
                cell_id=cell_id,
                site_id=row["site_id"].strip(),
                cluster=row["cluster"].strip(),
                vendor=row["vendor"].strip().upper(),
                band_mhz=int(row["band_mhz"]),
                status=row["status"].strip().lower(),
                decommissioned_at_epoch=decomm_ep,
            )
    if not cells:
        raise ValueError("cells CSV contains zero cell records.")
    return cells


def load_maintenance_windows(
    maintenance_csv: Path,
) -> tuple[dict[str, list[MaintenanceWindow]], list[MaintenanceWindow]]:
    """Load maintenance windows and convert IST boundaries to UTC epochs."""
    if not maintenance_csv.exists():
        raise FileNotFoundError(
            f"Missing maintenance schedule CSV: {maintenance_csv}"
        )
    by_site: dict[str, list[MaintenanceWindow]] = {}
    all_windows: list[MaintenanceWindow] = []
    with maintenance_csv.open("r", encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        _validate_csv_header(
            list(reader.fieldnames) if reader.fieldnames else None,
            REQUIRED_MAINTENANCE_COLUMNS,
            "maintenance",
        )
        for row in reader:
            start_ist = row["start_ist"].strip()
            end_ist = row["end_ist"].strip()
            win = MaintenanceWindow(
                ticket=row["ticket"].strip(),
                site_id=row["site_id"].strip(),
                activity=row["activity"].strip(),
                start_utc_epoch=parse_ist_to_utc_epoch(start_ist),
                end_utc_epoch=parse_ist_to_utc_epoch(end_ist),
                start_ist=start_ist,
                end_ist=end_ist,
            )
            by_site.setdefault(win.site_id, []).append(win)
            all_windows.append(win)
    return by_site, all_windows


def run_pipeline(
    cfg: PipelineConfig,
    persist: bool = True,
) -> dict[str, Any]:
    """Execute the end-to-end streaming pipeline with configured worker processes."""
    if cfg.workers < 1:
        raise ValueError("workers must be >= 1")
    if not cfg.kpi_csv.exists():
        raise FileNotFoundError(f"Missing KPI input CSV: {cfg.kpi_csv}")

    t0 = time.perf_counter()

    cells_meta = load_cells_metadata(cfg.cells_csv)
    maintenance_by_site, all_maintenance = load_maintenance_windows(
        cfg.maintenance_csv
    )

    sorted_sites = sorted({c.site_id for c in cells_meta.values()})
    site_to_worker = {
        site: idx % cfg.workers for idx, site in enumerate(sorted_sites)
    }
    cell_to_worker = {
        cid: site_to_worker[meta.site_id] for cid, meta in cells_meta.items()
    }

    worker_cells: list[dict[str, CellMeta]] = [{} for _ in range(cfg.workers)]
    for cid, meta in cells_meta.items():
        worker_cells[cell_to_worker[cid]][cid] = meta

    ctx = mp.get_context("spawn")
    in_queues = [ctx.Queue(maxsize=cfg.queue_maxsize) for _ in range(cfg.workers)]
    ctrl_queues = [ctx.Queue(maxsize=4) for _ in range(cfg.workers)]
    meta_queue = ctx.Queue()

    tmp_dir_obj = tempfile.TemporaryDirectory(prefix="signalshift_part_")
    try:
        tmp_path = Path(tmp_dir_obj.name)
        staging_paths = [tmp_path / f"worker_{wid}.sqlite" for wid in range(cfg.workers)]
        processes: list[mp.Process] = []
        for wid in range(cfg.workers):
            p = ctx.Process(
                target=worker_loop,
                args=(
                    wid,
                    str(staging_paths[wid]),
                    worker_cells[wid],
                    maintenance_by_site,
                    cfg.sleeping,
                    in_queues[wid],
                    meta_queue,
                    ctrl_queues[wid],
                    cfg.min_down_intervals,
                    persist,
                ),
            )
            p.start()
            processes.append(p)

        # Stream KPI CSV row by row with bounded per-worker batches
        batches: list[list[tuple[str, int, int, int, str, int, int, int, int]]] = [
            [] for _ in range(cfg.workers)
        ]
        streamed_rows = 0

        try:
            with cfg.kpi_csv.open("r", encoding="utf-8", newline="") as fh:
                reader = csv.reader(fh)
                header = next(reader, None)
                col_idx = _validate_csv_header(header, REQUIRED_KPI_COLUMNS, "KPI")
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
                    cell_id = row[i_cell].strip()
                    wid = cell_to_worker.get(cell_id)
                    if wid is None:
                        continue
                    ts_epoch = parse_utc_timestamp(row[i_ts])
                    record = (
                        cell_id,
                        ts_epoch,
                        int(row[i_seq]),
                        int(row[i_bytes]),
                        row[i_prb].strip(),
                        int(row[i_rrc]),
                        int(row[i_drop]) if i_drop is not None and row[i_drop].strip() else 0,
                        int(row[i_att]) if i_att is not None and row[i_att].strip() else 0,
                        int(row[i_avail]),
                    )
                    streamed_rows += 1
                    buf = batches[wid]
                    buf.append(record)
                    if len(buf) >= cfg.batch_size:
                        _put_to_worker(in_queues[wid], processes[wid], wid, ("BATCH", buf))
                        batches[wid] = []

            for wid in range(cfg.workers):
                if batches[wid]:
                    _put_to_worker(
                        in_queues[wid], processes[wid], wid, ("BATCH", batches[wid])
                    )
                    batches[wid] = []
                _put_to_worker(in_queues[wid], processes[wid], wid, ("FLUSH", None))

            min_ts_global: Optional[int] = None
            max_ts_global: Optional[int] = None
            total_raw_rows = 0
            total_clean_rows = 0

            for _, wid, w_raw, w_clean, w_min, w_max in _recv_worker_messages(
                meta_queue, processes, "INGESTED"
            ):
                total_raw_rows += w_raw
                total_clean_rows += w_clean
                if w_min is not None and (
                    min_ts_global is None or w_min < min_ts_global
                ):
                    min_ts_global = w_min
                if w_max is not None and (
                    max_ts_global is None or w_max > max_ts_global
                ):
                    max_ts_global = w_max

            if min_ts_global is None or max_ts_global is None:
                raise ValueError("KPI input contained no valid rows matching cells.csv")

            total_slots = (
                (max_ts_global - min_ts_global) // INTERVAL_SECONDS
            ) + 1

            for wid in range(cfg.workers):
                ctrl_queues[wid].put(("ANALYZE", min_ts_global, total_slots))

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

            all_cell_summaries: list[dict[str, Any]] = []
            all_down_runs: list[CellOutagePeriod] = []
            all_qualifying_outages: list[CellOutagePeriod] = []
            all_sleeping: list[SleepingCellSuspect] = []
            heatmap_rows: dict[str, list[str]] = {}

            for _, wid, payload in _recv_worker_messages(
                meta_queue, processes, "ANALYZED"
            ):
                for i in range(total_slots):
                    traffic_buckets[i] += payload["traffic_buckets"][i]
                    prb_sum_buckets[i] += payload["prb_sum_buckets"][i]
                    prb_cnt_buckets[i] += payload["prb_cnt_buckets"][i]
                    active_buckets[i] += payload["active_buckets"][i]
                    down_buckets[i] += payload["down_buckets"][i]
                for vname, vstats in payload["vendor_stats"].items():
                    vendor_stats[vname].merge(vstats)
                all_cell_summaries.extend(payload["cell_summaries"])
                all_down_runs.extend(payload["all_down_runs"])
                all_qualifying_outages.extend(payload["qualifying_outages"])
                all_sleeping.extend(payload["sleeping_suspects"])
                for cid, hrow in payload["heatmap_rows"].items():
                    heatmap_rows[cid] = list(hrow)

        except Exception:
            for p in processes:
                if p.is_alive():
                    p.terminate()
            raise
        finally:
            for p in processes:
                p.join(timeout=10)
                if p.is_alive():
                    p.terminate()
                    p.join(timeout=5)
    except BaseException:
        tmp_dir_obj.cleanup()
        raise

    if persist:
        # Keep staging_paths alive inside TemporaryDirectory until persistence completes
        _staging_paths_for_persist: Optional[list[Path]] = staging_paths
    else:
        _staging_paths_for_persist = None

    # Merge site-level incidents deterministically across all sites
    merged_incidents: list[MergedIncident] = merge_site_incidents(
        all_qualifying_outages, maintenance_by_site
    )

    # Color heatmap intervals for qualifying outages ('B'=planned, 'R'=unplanned)
    for inc in merged_incidents:
        code = "B" if inc.classification == "planned" else "R"
        for co in inc.cell_outages:
            row_chars = heatmap_rows.get(co.cell_id)
            if row_chars is None:
                continue
            for ep in range(co.start_epoch, co.end_epoch, INTERVAL_SECONDS):
                s_idx = (ep - min_ts_global) // INTERVAL_SECONDS
                if 0 <= s_idx < total_slots and row_chars[s_idx] != "D":
                    row_chars[s_idx] = code

    # Finalize cell records
    sleeping_ids = {s.cell_id for s in all_sleeping}
    all_cell_summaries.sort(key=lambda c: c["cell_id"])
    cells_output: list[dict[str, Any]] = []

    total_bytes = 0
    total_resets = 0
    total_expected_retired = 0
    total_expected_active = 0
    total_actual_active = 0
    total_down_intervals = 0
    total_isolated_down = 0
    decommissioned_cells_count = 0

    for c in all_cell_summaries:
        cid = c["cell_id"]
        expected_active = c["expected_active"]
        actual_active = c["actual_active_readings"]
        missing_readings = max(0, expected_active - actual_active)
        completeness_pct = (
            round((actual_active / expected_active) * 100.0, 2)
            if expected_active > 0
            else 100.0
        )
        cell_mean_prb = (
            round(c["prb_sum"] / c["prb_count"], 2) if c["prb_count"] > 0 else None
        )
        if c["status"] == "decommissioned" or c["decommissioned_at_epoch"] is not None:
            decommissioned_cells_count += 1

        total_bytes += c["total_bytes"]
        total_resets += c["counter_resets"]
        total_expected_retired += c["expected_retired"]
        total_expected_active += expected_active
        total_actual_active += actual_active
        total_down_intervals += c["down_intervals"]
        total_isolated_down += c["isolated_down_intervals"]

        decomm_utc = (
            format_utc_timestamp(c["decommissioned_at_epoch"])
            if c["decommissioned_at_epoch"] is not None
            else None
        )
        cells_output.append(
            {
                "cell_id": cid,
                "site_id": c["site_id"],
                "cluster": c["cluster"],
                "vendor": c["vendor"],
                "band_mhz": c["band_mhz"],
                "status": c["status"],
                "decommissioned_at_utc": decomm_utc,
                "expected_retired": c["expected_retired"],
                "expected_active": expected_active,
                "actual_unique": c["actual_unique"],
                "actual_active_readings": actual_active,
                "missing_readings": missing_readings,
                "completeness_pct": completeness_pct,
                "total_bytes": c["total_bytes"],
                "total_gb": bytes_to_gb(c["total_bytes"]),
                "counter_resets": c["counter_resets"],
                "mean_prb": cell_mean_prb,
                "empty_prb_count": c["empty_prb_count"],
                "down_intervals": c["down_intervals"],
                "isolated_down_intervals": c["isolated_down_intervals"],
                "is_sleeping_suspect": cid in sleeping_ids,
                "heatmap_row": "".join(heatmap_rows[cid]),
            }
        )

    # Global PRB arithmetic mean over all valid clean readings
    total_valid_prb = sum(v.valid_count for v in vendor_stats.values())
    total_empty_prb = sum(v.empty_count for v in vendor_stats.values())
    total_prb_sum = sum(v.norm_sum for v in vendor_stats.values())
    mean_prb_pct = (
        round(total_prb_sum / total_valid_prb, 2) if total_valid_prb > 0 else 0.0
    )

    duplicates_removed = total_raw_rows - total_clean_rows
    unexpected_missing = max(0, total_expected_active - total_actual_active)
    data_completeness_pct = (
        round((total_actual_active / total_expected_active) * 100.0, 2)
        if total_expected_active > 0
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

    # Traffic series
    traffic_series: list[dict[str, Any]] = []
    for idx in range(total_slots):
        ep = min_ts_global + idx * INTERVAL_SECONDS
        slot_prb = (
            round(prb_sum_buckets[idx] / prb_cnt_buckets[idx], 2)
            if prb_cnt_buckets[idx] > 0
            else None
        )
        traffic_series.append(
            {
                "slot_idx": idx,
                "ts_epoch": ep,
                "ts_utc": format_utc_timestamp(ep),
                "ts_ist": format_ist_timestamp(ep),
                "bytes": traffic_buckets[idx],
                "gb": round(traffic_buckets[idx] / BYTES_PER_GB, 4),
                "prb_sum": round(prb_sum_buckets[idx], 6),
                "prb_count": prb_cnt_buckets[idx],
                "mean_prb": slot_prb,
                "active_cells": active_buckets[idx],
                "down_cells": down_buckets[idx],
            }
        )

    # Serialize incidents
    incidents_output: list[dict[str, Any]] = []
    for inc in merged_incidents:
        incidents_output.append(
            {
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
        )

    # Serialize sleeping cells
    all_sleeping.sort(key=lambda s: s.cell_id)
    sleeping_output: list[dict[str, Any]] = []
    for sc in all_sleeping:
        sleeping_output.append(
            {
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
                            {
                                **slot,
                                "ts_ist": format_ist_timestamp(slot["ts_epoch"]),
                            }
                            for slot in r.slot_comparisons
                        ],
                    }
                    for r in sc.runs
                ],
                "timeline_slots": [
                    {
                        **slot,
                        "ts_ist": format_ist_timestamp(slot["ts_epoch"]),
                    }
                    for slot in sc.timeline_slots
                ],
                "explanation": sc.explanation,
            }
        )

    duration_seconds = round(time.perf_counter() - t0, 4)
    rows_per_second = (
        round(total_raw_rows / duration_seconds, 2)
        if duration_seconds > 0
        else 0.0
    )

    total_traffic_gb = bytes_to_gb(total_bytes)
    sorted_sleeping_ids = sorted(sc["cell_id"] for sc in sleeping_output)

    answers = {
        "A1": total_clean_rows,
        "A2": total_traffic_gb,
        "A3": unplanned_count,
        "A4": mean_prb_pct,
        "A5": ",".join(sorted_sleeping_ids),
        "A6": None,
        "A7": None,
        "change_request_status": "pending",
    }

    summary = {
        "total_cells": len(cells_output),
        "total_sites": len(sorted_sites),
        "decommissioned_cells": decommissioned_cells_count,
        "observation_start_utc": format_utc_timestamp(min_ts_global),
        "observation_end_utc": format_utc_timestamp(
            min_ts_global + total_slots * INTERVAL_SECONDS
        ),
        "observation_start_ist": format_ist_timestamp(min_ts_global),
        "observation_end_ist": format_ist_timestamp(
            min_ts_global + total_slots * INTERVAL_SECONDS
        ),
        "total_slots": total_slots,
        "total_traffic_bytes": total_bytes,
        "total_traffic_gb": total_traffic_gb,
        "mean_prb_pct": mean_prb_pct,
        "data_completeness_pct": data_completeness_pct,
        "planned_incidents": planned_count,
        "unplanned_incidents": unplanned_count,
        "total_incidents": len(incidents_output),
        "longest_unplanned_incident": longest_unplanned,
        "sleeping_cell_count": len(sleeping_output),
        "sleeping_cell_ids": sorted_sleeping_ids,
        "theoretical_grid_positions": len(cells_output) * total_slots,
        "expected_retired_intervals": total_expected_retired,
        "expected_active_readings": total_expected_active,
        "actual_active_readings": total_actual_active,
        "unexpected_missing_readings": unexpected_missing,
    }

    vendor_normalization_report = {
        vname: {
            "factor": VENDOR_PRB_FACTORS[vname],
            "valid_readings": vstats.valid_count,
            "empty_readings": vstats.empty_count,
            "raw_min": round(vstats.raw_min, 4)
            if vstats.raw_min is not None
            else None,
            "raw_max": round(vstats.raw_max, 4)
            if vstats.raw_max is not None
            else None,
            "normalized_min": round(vstats.norm_min, 4)
            if vstats.norm_min is not None
            else None,
            "normalized_max": round(vstats.norm_max, 4)
            if vstats.norm_max is not None
            else None,
            "mean_normalized_prb": round(vstats.norm_sum / vstats.valid_count, 2)
            if vstats.valid_count > 0
            else None,
        }
        for vname, vstats in sorted(vendor_stats.items())
    }

    pipeline_stats = {
        "measurements": {
            "raw_rows_processed": total_raw_rows,
            "clean_readings": total_clean_rows,
            "duplicates_removed": duplicates_removed,
            "unexpected_missing_readings": unexpected_missing,
            "expected_retired_intervals": total_expected_retired,
            "expected_active_readings": total_expected_active,
            "counter_resets": total_resets,
            "empty_prb_readings": total_empty_prb,
            "down_cell_intervals": total_down_intervals,
            "isolated_down_intervals": total_isolated_down,
            "qualifying_cell_outage_periods": len(all_qualifying_outages),
            "merged_site_incidents": len(incidents_output),
            "processing_duration_seconds": duration_seconds,
            "rows_per_second": rows_per_second,
        },
        "configuration": {
            "workers": cfg.workers,
            "batch_size": cfg.batch_size,
            "queue_maxsize": cfg.queue_maxsize,
            "late_arrival_window_seconds": 7200,
            "min_down_intervals": cfg.min_down_intervals,
            "sleeping_min_consecutive_intervals": cfg.sleeping.min_consecutive_intervals,
            "sleeping_min_historical_bytes": cfg.sleeping.min_historical_bytes,
            "sleeping_min_historical_positive_ratio": cfg.sleeping.min_historical_positive_ratio,
        },
        "vendor_normalization": vendor_normalization_report,
        "data_dictionary_discrepancy": DATA_DICTIONARY_DISCREPANCY,
    }

    grid_meta = {
        "grid_start_epoch": min_ts_global,
        "interval_seconds": INTERVAL_SECONDS,
        "total_slots": total_slots,
        "slot_timestamps_utc": [
            format_utc_timestamp(min_ts_global + i * INTERVAL_SECONDS)
            for i in range(total_slots)
        ],
        "slot_timestamps_ist": [
            format_ist_timestamp(min_ts_global + i * INTERVAL_SECONDS)
            for i in range(total_slots)
        ],
    }

    maintenance_serialized = [
        {
            "ticket": w.ticket,
            "site_id": w.site_id,
            "activity": w.activity,
            "start_ist": w.start_ist,
            "end_ist": w.end_ist,
            "start_utc": format_utc_timestamp(w.start_utc_epoch),
            "end_utc": format_utc_timestamp(w.end_utc_epoch),
        }
        for w in all_maintenance
    ]

    down_runs_serialized = [
        {
            "cell_id": r.cell_id,
            "site_id": r.site_id,
            "cluster": r.cluster,
            "vendor": r.vendor,
            "start_epoch": r.start_epoch,
            "end_epoch": r.end_epoch,
            "down_intervals": r.down_intervals,
        }
        for r in all_down_runs
    ]

    results = {
        "summary": summary,
        "answers": answers,
        "pipeline_stats": pipeline_stats,
        "baseline_summary": summary,
        "baseline_answers": answers,
        "baseline_pipeline_stats": pipeline_stats,
        "change_request": {
            "applied": False,
            "min_down_intervals_before": cfg.min_down_intervals,
            "min_down_intervals_after": None,
        },
        "grid_meta": grid_meta,
        "maintenance_windows": maintenance_serialized,
        "cells": cells_output,
        "traffic_series": traffic_series,
        "incidents": incidents_output,
        "sleeping_cells": sleeping_output,
        "all_down_runs": down_runs_serialized,
    }

    try:
        if persist:
            persist_pipeline_results(
                cfg.db_path,
                results,
                staging_db_paths=_staging_paths_for_persist,
            )
    finally:
        tmp_dir_obj.cleanup()

    return results


def _results_match(res1: dict[str, Any], res2: dict[str, Any]) -> bool:
    """Compare deterministic analytical outputs across different worker counts."""
    keys_to_compare = [
        ("answers", res1["answers"], res2["answers"]),
        ("summary", res1["summary"], res2["summary"]),
        ("incidents", res1["incidents"], res2["incidents"]),
        ("sleeping_cells", res1["sleeping_cells"], res2["sleeping_cells"]),
        ("traffic_series", res1["traffic_series"], res2["traffic_series"]),
        ("cells", res1["cells"], res2["cells"]),
    ]
    for _, a, b in keys_to_compare:
        if a != b:
            return False
    return True


def main() -> None:
    parser = argparse.ArgumentParser(
        description="SignalShift streaming telecom KPI pipeline"
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=4,
        help="Number of worker processes (default: 4)",
    )
    parser.add_argument(
        "--benchmark",
        action="store_true",
        help="Run pipeline benchmark comparing 1 worker vs 4 workers",
    )
    parser.add_argument(
        "--kpi",
        type=Path,
        default=PipelineConfig().kpi_csv,
        help="Path to kpi_5min.csv",
    )
    parser.add_argument(
        "--cells",
        type=Path,
        default=PipelineConfig().cells_csv,
        help="Path to cells.csv",
    )
    parser.add_argument(
        "--maintenance",
        type=Path,
        default=PipelineConfig().maintenance_csv,
        help="Path to maintenance.csv",
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=PipelineConfig().db_path,
        help="Output SQLite database path",
    )
    parser.add_argument(
        "--min-down-intervals",
        type=int,
        default=2,
        help="Minimum consecutive down intervals for an outage (default: 2)",
    )
    parser.add_argument(
        "--apply-late",
        type=Path,
        default=None,
        help="Apply incremental late CSV corrections on existing persisted DB",
    )
    args = parser.parse_args()

    if args.apply_late is not None:
        from backend.apply_change import apply_late_correction

        report = apply_late_correction(
            late_csv=args.apply_late,
            db_path=args.db,
            cells_csv=args.cells,
            maintenance_csv=args.maintenance,
            min_down_intervals=args.min_down_intervals,
        )
        print(json.dumps(report, indent=2))
        return

    if args.benchmark:
        cfg_1 = PipelineConfig(
            kpi_csv=args.kpi,
            cells_csv=args.cells,
            maintenance_csv=args.maintenance,
            db_path=args.db,
            workers=1,
        )
        cfg_4 = PipelineConfig(
            kpi_csv=args.kpi,
            cells_csv=args.cells,
            maintenance_csv=args.maintenance,
            db_path=args.db,
            workers=4,
        )
        res_1 = run_pipeline(cfg_1, persist=False)
        res_4 = run_pipeline(cfg_4, persist=True)
        match = _results_match(res_1, res_4)
        m1 = res_1["pipeline_stats"]["measurements"]
        m4 = res_4["pipeline_stats"]["measurements"]
        report = {
            "benchmark_scope": "End-to-end streaming CSV ingestion, deduplication, chronological analytics, incident merging, sleeping-cell detection, and SQLite staging (excludes frontend rendering).",
            "runs": [
                {
                    "workers": 1,
                    "total_input_rows": m1["raw_rows_processed"],
                    "processing_duration_seconds": m1["processing_duration_seconds"],
                    "rows_per_second": m1["rows_per_second"],
                },
                {
                    "workers": 4,
                    "total_input_rows": m4["raw_rows_processed"],
                    "processing_duration_seconds": m4["processing_duration_seconds"],
                    "rows_per_second": m4["rows_per_second"],
                },
            ],
            "analytical_results_match": match,
            "answers": res_4["answers"],
        }
        print(json.dumps(report, indent=2))
        return

    cfg = PipelineConfig(
        kpi_csv=args.kpi,
        cells_csv=args.cells,
        maintenance_csv=args.maintenance,
        db_path=args.db,
        workers=args.workers,
    )
    res = run_pipeline(cfg, persist=True)
    output = {
        "summary": res["summary"],
        "answers": res["answers"],
        "measurements": res["pipeline_stats"]["measurements"],
        "vendor_normalization": res["pipeline_stats"]["vendor_normalization"],
    }
    print(json.dumps(output, indent=2))


if __name__ == "__main__":
    main()
