"""API contract and endpoint integration tests."""

from __future__ import annotations

import csv
from pathlib import Path

from fastapi.testclient import TestClient

from backend.config import HANDOVER_REF, PipelineConfig
from backend.main import create_app
from backend.pipeline import run_pipeline


def _build_sample_db(tmp_path: Path) -> Path:
    cells_csv = tmp_path / "cells.csv"
    maint_csv = tmp_path / "maintenance.csv"
    kpi_csv = tmp_path / "kpi_5min.csv"
    db_path = tmp_path / "api_test.db"

    with cells_csv.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["cell_id", "site_id", "cluster", "vendor", "band_mhz", "status", "decommissioned_at"])
        w.writerow(["MH1000-1", "MH1000", "CL-01", "ALPHA", 700, "active", ""])
        w.writerow(["MH1000-2", "MH1000", "CL-01", "ALPHA", 1800, "active", ""])

    with maint_csv.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["ticket", "site_id", "activity", "start_ist", "end_ist"])

    with kpi_csv.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["ingest_seq", "ts", "cell_id", "dl_bytes_total", "prb_util", "rrc_conn", "drop_calls", "call_attempts", "avail_sec"])
        w.writerow([1, "2026-12-07T00:00:00Z", "MH1000-1", 1000, "10.0", 1, 0, 1, 0])
        w.writerow([2, "2026-12-07T00:05:00Z", "MH1000-1", 1000, "10.0", 1, 0, 1, 0])
        w.writerow([3, "2026-12-07T00:00:00Z", "MH1000-2", 2000, "20.0", 2, 0, 2, 300])

    run_pipeline(
        PipelineConfig(kpi_csv=kpi_csv, cells_csv=cells_csv, maintenance_csv=maint_csv, db_path=db_path, workers=2),
        persist=True,
    )
    return db_path


def test_handover_ref_contract_across_all_routes_and_errors(tmp_path: Path) -> None:
    db_path = _build_sample_db(tmp_path)
    app = create_app(db_path=db_path, auto_run_if_missing=False)
    client = TestClient(app)

    ok_routes = [
        "/api/health",
        "/api/summary",
        "/api/answers",
        "/api/traffic",
        "/api/incidents",
        "/api/incidents/INC-001",
        "/api/heatmap",
        "/api/sleeping-cells",
        "/api/cells/MH1000-1",
        "/api/pipeline/stats",
        "/api/incidents?classification=planned",  # empty result
    ]
    for path in ok_routes:
        resp = client.get(path)
        assert resp.status_code == 200, path
        payload = resp.json()
        assert isinstance(payload, dict), path
        assert payload.get("handover_ref") == HANDOVER_REF, path

    # 404 resource not found & unknown path
    for missing_path in ["/api/incidents/INC-999", "/api/cells/UNKNOWN-1", "/api/nonexistent"]:
        resp = client.get(missing_path)
        assert resp.status_code == 404, missing_path
        payload = resp.json()
        assert payload.get("handover_ref") == HANDOVER_REF, missing_path

    # 422 validation error
    resp_422 = client.get("/api/incidents?classification=bogus")
    assert resp_422.status_code == 422
    assert resp_422.json().get("handover_ref") == HANDOVER_REF

    # Disabled default OpenAPI JSON endpoint returns 404 WITH handover_ref
    resp_docs = client.get("/openapi.json")
    assert resp_docs.status_code == 404
    assert resp_docs.json().get("handover_ref") == HANDOVER_REF
