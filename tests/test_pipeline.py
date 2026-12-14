"""End-to-end streaming pipeline tests using synthetic fixtures and multi-worker parity."""

from __future__ import annotations

import csv
import sqlite3
from pathlib import Path

import pytest

from backend.config import PipelineConfig
from backend.pipeline import _results_match, run_pipeline


def _write_csv(path: Path, header: list[str], rows: list[list[object]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(header)
        writer.writerows(rows)


def test_deduplication_late_arrival_boundary_and_decommissioned_cell(tmp_path: Path) -> None:
    cells_csv = tmp_path / "cells.csv"
    maint_csv = tmp_path / "maintenance.csv"
    kpi_csv = tmp_path / "kpi_5min.csv"
    db_path = tmp_path / "test.db"

    _write_csv(
        cells_csv,
        ["cell_id", "site_id", "cluster", "vendor", "band_mhz", "status", "decommissioned_at"],
        [
            ["S1-1", "S1", "CL-01", "ALPHA", 700, "active", ""],
            ["S2-1", "S2", "CL-01", "CHARLIE", 1800, "decommissioned", "2026-12-07T00:10:00Z"],
        ],
    )
    _write_csv(maint_csv, ["ticket", "site_id", "activity", "start_ist", "end_ist"], [])

    # Include:
    # - duplicate at (S1-1, 00:05) where higher ingest_seq arrives BEFORE lower ingest_seq
    #   changing BOTH traffic counter (2500 vs 999999) AND availability (300 vs 0)!
    # - late arrival at exact 2-hour boundary (00:10 arrives after 02:10!)
    # - decommissioned cell S2-1 reporting at 00:00 and 00:05, plus an ignored reading AT 00:10:00Z boundary
    _write_csv(
        kpi_csv,
        ["ingest_seq", "ts", "cell_id", "dl_bytes_total", "prb_util", "rrc_conn", "drop_calls", "call_attempts", "avail_sec"],
        [
            [1, "2026-12-07T00:00:00Z", "S1-1", 1000, "10.0", 1, 0, 1, 0],
            [50, "2026-12-07T00:05:00Z", "S1-1", 2500, "20.0", 2, 0, 2, 300],  # Winner (not down!)
            [10, "2026-12-07T00:05:00Z", "S1-1", 999999, "90.0", 2, 0, 2, 0],  # Stale duplicate (had avail=0!)
            [20, "2026-12-07T02:10:00Z", "S1-1", 5000, "", 1, 0, 1, 300],  # Empty PRB
            # Exact 2-hour late arrival for 00:10:00Z arriving after 02:10:00Z
            [25, "2026-12-07T00:10:00Z", "S1-1", 4000, "0.0", 1, 0, 1, 300],  # Valid zero PRB
            # Decommissioned cell S2-1 active intervals (CHARLIE PRB=0.5 -> 50.0)
            [30, "2026-12-07T00:00:00Z", "S2-1", 10000, "0.5", 3, 0, 4, 300],
            [31, "2026-12-07T00:05:00Z", "S2-1", 11000, "0.5", 3, 0, 4, 300],
        ],
    )

    cfg_1 = PipelineConfig(kpi_csv=kpi_csv, cells_csv=cells_csv, maintenance_csv=maint_csv, db_path=db_path, workers=1)
    cfg_4 = PipelineConfig(kpi_csv=kpi_csv, cells_csv=cells_csv, maintenance_csv=maint_csv, db_path=db_path, workers=4)

    res_1 = run_pipeline(cfg_1, persist=False)
    res_4 = run_pipeline(cfg_4, persist=True)

    assert _results_match(res_1, res_4) is True

    m = res_4["pipeline_stats"]["measurements"]
    assert m["raw_rows_processed"] == 7
    assert m["clean_readings"] == 6
    assert m["duplicates_removed"] == 1
    assert m["empty_prb_readings"] == 1
    # Because duplicate at 00:05 selected avail_sec=300 over 0, 00:00 is isolated (0 incidents!)
    assert m["isolated_down_intervals"] == 1
    assert m["merged_site_incidents"] == 0

    # S1-1: 1000 -> 2500 (+1500) -> 4000 (+1500) -> 5000 (+1000) = 4000 bytes
    # S2-1: 10000 -> 11000 (+1000) = 1000 bytes
    assert res_4["summary"]["total_traffic_bytes"] == 5000

    # Valid PRB values: S1-1 (10.0, 20.0, 0.0) and S2-1 (50.0, 50.0) -> 130 / 5 = 26.0
    assert res_4["summary"]["mean_prb_pct"] == 26.0

    # Grid spans 00:00..02:10 -> 27 slots total.
    # S2-1 retired at 00:10 (slot 2..26 = 25 retired intervals), expected_active = 2, actual_active = 2 -> 0 missing!
    s2 = next(c for c in res_4["cells"] if c["cell_id"] == "S2-1")
    assert s2["expected_retired"] == 25
    assert s2["expected_active"] == 2
    assert s2["missing_readings"] == 0
    assert s2["heatmap_row"][2:] == "D" * 25

    # Repeated execution must overwrite cleanly without accumulating duplicate rows
    res_repeat = run_pipeline(cfg_4, persist=True)
    assert _results_match(res_4, res_repeat) is True
    conn = sqlite3.connect(str(db_path))
    try:
        assert conn.execute("SELECT COUNT(*) FROM cells").fetchone()[0] == 2
        assert conn.execute("SELECT COUNT(*) FROM traffic_series").fetchone()[0] == 27
    finally:
        conn.close()


def test_empty_and_invalid_csv_inputs_raise_clear_errors(tmp_path: Path) -> None:
    cells_csv = tmp_path / "cells.csv"
    maint_csv = tmp_path / "maintenance.csv"
    kpi_csv = tmp_path / "kpi_5min.csv"
    db_path = tmp_path / "err.db"

    cfg = PipelineConfig(kpi_csv=kpi_csv, cells_csv=cells_csv, maintenance_csv=maint_csv, db_path=db_path, workers=1)

    # Missing file
    with pytest.raises(FileNotFoundError):
        run_pipeline(cfg, persist=False)

    _write_csv(
        cells_csv,
        ["cell_id", "site_id", "cluster", "vendor", "band_mhz", "status", "decommissioned_at"],
        [["S1-1", "S1", "CL-01", "ALPHA", 700, "active", ""]],
    )
    _write_csv(maint_csv, ["ticket", "site_id", "activity", "start_ist", "end_ist"], [])

    # Invalid KPI CSV headers
    _write_csv(kpi_csv, ["bad_col_a", "bad_col_b"], [[1, 2]])
    with pytest.raises(ValueError, match="missing required columns"):
        run_pipeline(cfg, persist=False)

    # Empty KPI CSV (header only, zero rows)
    _write_csv(
        kpi_csv,
        ["ingest_seq", "ts", "cell_id", "dl_bytes_total", "prb_util", "rrc_conn", "avail_sec"],
        [],
    )
    with pytest.raises(ValueError, match="zero|no valid rows"):
        run_pipeline(cfg, persist=False)


def _crashing_worker(*args, **kwargs):
    raise RuntimeError("Simulated worker crash")


def test_worker_failure_raises_instead_of_partial_success(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import backend.pipeline as pipeline_mod

    cells_csv = tmp_path / "cells.csv"
    maint_csv = tmp_path / "maintenance.csv"
    kpi_csv = tmp_path / "kpi_5min.csv"
    db_path = tmp_path / "fail.db"

    _write_csv(
        cells_csv,
        ["cell_id", "site_id", "cluster", "vendor", "band_mhz", "status", "decommissioned_at"],
        [["S1-1", "S1", "CL-01", "ALPHA", 700, "active", ""]],
    )
    _write_csv(maint_csv, ["ticket", "site_id", "activity", "start_ist", "end_ist"], [])
    _write_csv(
        kpi_csv,
        ["ingest_seq", "ts", "cell_id", "dl_bytes_total", "prb_util", "rrc_conn", "avail_sec"],
        [[1, "2026-12-07T00:00:00Z", "S1-1", 1000, "10.0", 1, 300]],
    )

    monkeypatch.setattr(pipeline_mod, "worker_loop", _crashing_worker)
    cfg = PipelineConfig(kpi_csv=kpi_csv, cells_csv=cells_csv, maintenance_csv=maint_csv, db_path=db_path, workers=2)
    with pytest.raises(RuntimeError, match="crashed unexpectedly|failed"):
        run_pipeline(cfg, persist=False)
