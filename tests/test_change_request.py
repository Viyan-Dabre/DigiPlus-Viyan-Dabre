"""Regression tests for incremental late-row corrections and revised incident rules."""

from __future__ import annotations

import csv
from pathlib import Path

from fastapi.testclient import TestClient

from backend.apply_change import apply_late_correction
from backend.config import HANDOVER_REF, PipelineConfig
from backend.main import create_app
from backend.pipeline import run_pipeline


def _write_csv(path: Path, header: list[str], rows: list[list[object]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(header)
        writer.writerows(rows)


def test_incremental_late_correction_full_lifecycle_and_replay_parity(
    tmp_path: Path,
) -> None:
    cells_csv = tmp_path / "cells.csv"
    maint_csv = tmp_path / "maintenance.csv"
    kpi_csv = tmp_path / "kpi_5min.csv"
    late_csv = tmp_path / "kpi_late.csv"
    merged_csv = tmp_path / "kpi_merged_replay.csv"
    db_inc = tmp_path / "inc.db"
    db_replay = tmp_path / "replay.db"

    _write_csv(
        cells_csv,
        ["cell_id", "site_id", "cluster", "vendor", "band_mhz", "status", "decommissioned_at"],
        [
            ["S1-1", "S1", "CL-01", "ALPHA", 700, "active", ""],   # Traffic + reset + outage tests
            ["S1-2", "S1", "CL-01", "ALPHA", 1800, "active", ""],  # Site incident remerging
            ["S2-1", "S2", "CL-02", "BRAVO", 700, "active", ""],   # Unaffected site: 2-down excluded under 3
            ["S3-1", "S3", "CL-03", "CHARLIE", 700, "active", ""], # Planned maintenance + outage broken
        ],
    )
    _write_csv(
        maint_csv,
        ["ticket", "site_id", "activity", "start_ist", "end_ist"],
        # 2026-12-07 05:30 IST .. 06:00 IST == 2026-12-07 00:00 UTC .. 00:30 UTC
        [["CHG-500", "S1", "Patch", "2026-12-07 05:30", "2026-12-07 06:00"]],
    )

    kpi_header = [
        "ingest_seq",
        "ts",
        "cell_id",
        "dl_bytes_total",
        "prb_util",
        "rrc_conn",
        "drop_calls",
        "call_attempts",
        "avail_sec",
    ]
    baseline_rows: list[list[object]] = [
        # S1-1: 00:00 (1000, down), 00:05 MISSING (gap!), 00:10 (500 -> reset!), 00:15 (800, up)
        [10, "2026-12-07T00:00:00Z", "S1-1", 1000, "10.0", 1, 0, 1, 0],
        [11, "2026-12-07T00:10:00Z", "S1-1", 500, "10.0", 0, 0, 0, 0],
        [12, "2026-12-07T00:15:00Z", "S1-1", 800, "10.0", 2, 0, 2, 300],
        # S1-2: 3 consecutive downs (00:05..00:15) -> 3-interval outage, overlaps S1-1
        [20, "2026-12-07T00:05:00Z", "S1-2", 2000, "10.0", 0, 0, 0, 0],
        [21, "2026-12-07T00:10:00Z", "S1-2", 2000, "10.0", 0, 0, 0, 0],
        [22, "2026-12-07T00:15:00Z", "S1-2", 2000, "10.0", 0, 0, 0, 0],
        # S2-1 (unaffected by late file): 2 consecutive downs -> incident under min=2, excluded under min=3
        [30, "2026-12-07T00:00:00Z", "S2-1", 3000, "20.0", 0, 0, 0, 0],
        [31, "2026-12-07T00:05:00Z", "S2-1", 3000, "20.0", 0, 0, 0, 0],
        [32, "2026-12-07T00:10:00Z", "S2-1", 4000, "20.0", 2, 0, 2, 300],
        # S3-1: 3 consecutive downs (00:00..00:10) -> middle slot 00:05 will be replaced with avail=300!
        [40, "2026-12-07T00:00:00Z", "S3-1", 5000, "0.2", 0, 0, 0, 0],
        [41, "2026-12-07T00:05:00Z", "S3-1", 5000, "0.2", 0, 0, 0, 0],
        [42, "2026-12-07T00:10:00Z", "S3-1", 5000, "0.2", 0, 0, 0, 0],
    ]
    _write_csv(kpi_csv, kpi_header, baseline_rows)

    base_res = run_pipeline(
        PipelineConfig(
            kpi_csv=kpi_csv,
            cells_csv=cells_csv,
            maintenance_csv=maint_csv,
            db_path=db_inc,
            workers=2,
            min_down_intervals=2,
        ),
        persist=True,
    )
    # Baseline: S1-2 planned (00:05..00:20 inside CHG-500 00:00..00:30), S2-1 unplanned, S3-1 unplanned -> A3 = 2
    assert base_res["answers"]["A1"] == 12
    assert base_res["answers"]["A3"] == 2

    # Remove original kpi_5min.csv to prove incremental correction does NOT reread it
    kpi_csv.unlink()
    assert not kpi_csv.exists()

    late_rows: list[list[object]] = [
        # 1) Gap fill into S1-1 00:05 with counter=1200, avail=0:
        #    - Creates a 3-down run (00:00, 00:05, 00:10) on S1-1
        #    - Changes S1-1 traffic: 1000->1200 (+200), 1200->500 (reset +500), 500->800 (+300) = 1000
        #      (vs baseline: 1000->500 reset +500, 500->800 +300 = 800)
        [100, "2026-12-07T00:05:00Z", "S1-1", 1200, "10.0", 0, 0, 0, 0],
        # 2) Multiple corrections to same interval (S1-1 00:05): lower seq ignored, higher seq wins
        [99, "2026-12-07T00:05:00Z", "S1-1", 99999, "10.0", 0, 0, 0, 300],
        [105, "2026-12-07T00:05:00Z", "S1-1", 1300, "10.0", 0, 0, 0, 0],
        # 3) Lower and equal ingest_seq against baseline S1-1 00:15 (seq=12) -> ignored
        [11, "2026-12-07T00:15:00Z", "S1-1", 999999, "10.0", 2, 0, 2, 300],
        [12, "2026-12-07T00:15:00Z", "S1-1", 999999, "10.0", 2, 0, 2, 300],
        # 4) Higher ingest_seq on S3-1 00:05 breaking existing outage (avail=300) and adding traffic (+400)
        #    and also replacing S3-1 00:10 to test removing/changing counter behavior
        [200, "2026-12-07T00:05:00Z", "S3-1", 5400, "0.2", 5, 0, 5, 300],
        [201, "2026-12-07T00:10:00Z", "S3-1", 5600, "0.2", 5, 0, 5, 0],
    ]
    _write_csv(late_csv, kpi_header, late_rows)

    report = apply_late_correction(
        late_csv=late_csv,
        db_path=db_inc,
        cells_csv=cells_csv,
        maintenance_csv=maint_csv,
        min_down_intervals=3,
    )

    assert report["reread_original_kpi_csv"] is False
    assert report["answers"]["A1"] == 12  # Original A1 preserved
    assert report["answers"]["A3"] == 2   # Original A3 preserved
    assert report["revised"]["clean_readings"] == 13
    assert report["revised"]["planned_incidents"] == 1  # S1-1 + S1-2 merged inside CHG-500
    assert report["revised"]["unplanned_incidents"] == 0  # S2-1 excluded (len=2), S3-1 broken!
    assert report["answers"]["A7"] == 0

    # Idempotency: reapplying the exact same late file produces identical results
    report_2 = apply_late_correction(
        late_csv=late_csv,
        db_path=db_inc,
        cells_csv=cells_csv,
        maintenance_csv=maint_csv,
        min_down_intervals=3,
    )
    assert report_2["late_row_stats"]["new_readings_inserted"] == 0
    assert report_2["late_row_stats"]["existing_readings_replaced"] == 0
    assert report_2["late_row_stats"]["stale_or_duplicate_ignored"] == len(late_rows)
    assert report_2["revised"] == report["revised"]
    assert report_2["answers"] == report["answers"]

    # Full-replay parity check: combine baseline + late rows and run full pipeline with min_down_intervals=3
    _write_csv(merged_csv, kpi_header, baseline_rows + late_rows)
    replay_res = run_pipeline(
        PipelineConfig(
            kpi_csv=merged_csv,
            cells_csv=cells_csv,
            maintenance_csv=maint_csv,
            db_path=db_replay,
            workers=2,
            min_down_intervals=3,
        ),
        persist=False,
    )
    assert report["revised"]["total_traffic_bytes"] == replay_res["summary"]["total_traffic_bytes"]
    assert report["revised"]["clean_readings"] == replay_res["pipeline_stats"]["measurements"]["clean_readings"]
    assert report["revised"]["unplanned_incidents"] == replay_res["summary"]["unplanned_incidents"]
    assert report["revised"]["planned_incidents"] == replay_res["summary"]["planned_incidents"]

    # API contract check on /api/answers and /api/change-request
    app = create_app(db_path=db_inc, auto_run_if_missing=False)
    client = TestClient(app)

    ans_resp = client.get("/api/answers")
    assert ans_resp.status_code == 200
    assert ans_resp.json()["handover_ref"] == HANDOVER_REF
    ans_data = ans_resp.json()["data"]["answers"]
    assert ans_data["A1"] == 12
    assert ans_data["A3"] == 2
    assert ans_data["A6"] == report["answers"]["A6"]
    assert ans_data["A7"] == 0

    cr_resp = client.get("/api/change-request")
    assert cr_resp.status_code == 200
    assert cr_resp.json()["handover_ref"] == HANDOVER_REF
    assert cr_resp.json()["data"]["change_request"]["applied"] is True


def test_late_correction_creating_and_removing_counter_reset(tmp_path: Path) -> None:
    cells_csv = tmp_path / "cells.csv"
    maint_csv = tmp_path / "maintenance.csv"
    kpi_csv = tmp_path / "kpi_5min.csv"
    late_create = tmp_path / "late_create.csv"
    late_remove = tmp_path / "late_remove.csv"
    db_path = tmp_path / "reset.db"

    _write_csv(
        cells_csv,
        ["cell_id", "site_id", "cluster", "vendor", "band_mhz", "status", "decommissioned_at"],
        [["C1-1", "C1", "CL-01", "ALPHA", 700, "active", ""]],
    )
    _write_csv(maint_csv, ["ticket", "site_id", "activity", "start_ist", "end_ist"], [])
    kpi_header = [
        "ingest_seq", "ts", "cell_id", "dl_bytes_total", "prb_util",
        "rrc_conn", "drop_calls", "call_attempts", "avail_sec",
    ]
    _write_csv(
        kpi_csv,
        kpi_header,
        [
            [1, "2026-12-07T00:00:00Z", "C1-1", 1000, "5.0", 1, 0, 1, 300],
            [2, "2026-12-07T00:10:00Z", "C1-1", 2000, "5.0", 1, 0, 1, 300],
        ],
    )
    run_pipeline(
        PipelineConfig(kpi_csv=kpi_csv, cells_csv=cells_csv, maintenance_csv=maint_csv, db_path=db_path, workers=1),
        persist=True,
    )

    # Insert 00:05 with counter=3000 -> creates a reset at 00:10 (2000 < 3000) -> 1000->3000 (+2000), 3000->2000 (+2000) = 4000 bytes
    _write_csv(
        late_create,
        kpi_header,
        [[10, "2026-12-07T00:05:00Z", "C1-1", 3000, "5.0", 1, 0, 1, 300]],
    )
    rep1 = apply_late_correction(
        late_csv=late_create, db_path=db_path, cells_csv=cells_csv, maintenance_csv=maint_csv, min_down_intervals=3
    )
    assert rep1["revised"]["total_traffic_bytes"] == 4000

    # Replace 00:05 with counter=1500 -> removes the reset -> 1000->1500 (+500), 1500->2000 (+500) = 1000 bytes
    _write_csv(
        late_remove,
        kpi_header,
        [[20, "2026-12-07T00:05:00Z", "C1-1", 1500, "5.0", 1, 0, 1, 300]],
    )
    rep2 = apply_late_correction(
        late_csv=late_remove, db_path=db_path, cells_csv=cells_csv, maintenance_csv=maint_csv, min_down_intervals=3
    )
    assert rep2["revised"]["total_traffic_bytes"] == 1000
