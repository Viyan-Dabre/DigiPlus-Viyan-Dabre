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
        "/api/heatmap?search=NONEXISTENT",        # empty result
        "/api/sleeping-cells?search=NONEXISTENT", # empty result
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

    # 405 Method Not Allowed
    resp_405 = client.post("/api/summary")
    assert resp_405.status_code == 405
    assert resp_405.json().get("handover_ref") == HANDOVER_REF

    # 422 validation errors (invalid enum + invalid timestamp)
    for bad_query in [
        "/api/incidents?classification=bogus",
        "/api/traffic?start=not-a-timestamp",
        "/api/incidents?end=invalid-date",
    ]:
        resp_422 = client.get(bad_query)
        assert resp_422.status_code == 422, bad_query
        assert resp_422.json().get("handover_ref") == HANDOVER_REF

    # Disabled default OpenAPI JSON endpoint returns 404 WITH handover_ref
    resp_docs = client.get("/openapi.json")
    assert resp_docs.status_code == 404
    assert resp_docs.json().get("handover_ref") == HANDOVER_REF


def test_500_internal_error_enforces_handover_ref_without_leaking_paths(tmp_path: Path) -> None:
    db_path = _build_sample_db(tmp_path)
    app = create_app(
        db_path=db_path,
        auto_run_if_missing=False,
        frontend_dist=tmp_path / "no_dist",
    )

    @app.get("/api/test-boom")
    def boom():
        raise RuntimeError("C:\\secret\\internal\\path\\leak.db failed")

    client = TestClient(app, raise_server_exceptions=False)
    resp = client.get("/api/test-boom")
    assert resp.status_code == 500
    body = resp.json()
    assert body.get("handover_ref") == HANDOVER_REF
    assert "C:\\secret" not in str(body)
    assert "details" not in body.get("error", {})


def test_missing_database_returns_clean_503_with_handover_ref(tmp_path: Path) -> None:
    missing_db = tmp_path / "does_not_exist.db"
    app = create_app(db_path=missing_db, auto_run_if_missing=False)
    client = TestClient(app)

    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.json()["handover_ref"] == HANDOVER_REF
    assert health.json()["data"]["database_ready"] is False

    summary = client.get("/api/summary")
    assert summary.status_code == 503
    assert summary.json()["handover_ref"] == HANDOVER_REF


def test_production_mode_spa_serving_and_health_contract(tmp_path: Path) -> None:
    db_path = _build_sample_db(tmp_path)
    dist_dir = tmp_path / "dist"
    (dist_dir / "assets").mkdir(parents=True)
    (dist_dir / "index.html").write_text("<html><body>SignalShift SPA</body></html>", encoding="utf-8")
    (dist_dir / "assets" / "app.js").write_text("console.log('ok');", encoding="utf-8")
    (dist_dir / "secret.db").write_text("not-served", encoding="utf-8")

    prod_app = create_app(
        db_path=db_path,
        auto_run_if_missing=False,
        frontend_dist=dist_dir,
        app_env="production",
    )
    client = TestClient(prod_app)

    # Health check returns 200 when DB is valid
    h = client.get("/api/health")
    assert h.status_code == 200
    assert h.json()["handover_ref"] == HANDOVER_REF
    assert h.json()["data"]["database_ready"] is True

    # Root and SPA refresh routes serve index.html
    root = client.get("/")
    assert root.status_code == 200
    assert "SignalShift SPA" in root.text

    spa_route = client.get("/incident-explorer")
    assert spa_route.status_code == 200
    assert "SignalShift SPA" in spa_route.text

    # Asset serving works
    js = client.get("/assets/app.js")
    assert js.status_code == 200
    assert "console.log" in js.text

    # Unknown API routes NEVER return index.html -> JSON 404 with handover_ref
    api_404 = client.get("/api/does-not-exist")
    assert api_404.status_code == 404
    assert api_404.json()["handover_ref"] == HANDOVER_REF

    # Blocked extensions (.db) are not exposed
    db_404 = client.get("/secret.db")
    assert db_404.status_code == 404
    assert db_404.json()["handover_ref"] == HANDOVER_REF

    # Missing DB in production returns 503 on /api/health with handover_ref
    prod_missing = create_app(
        db_path=tmp_path / "missing_prod.db",
        auto_run_if_missing=False,
        frontend_dist=dist_dir,
        app_env="production",
    )
    c_missing = TestClient(prod_missing)
    h_fail = c_missing.get("/api/health")
    assert h_fail.status_code == 503
    assert h_fail.json()["handover_ref"] == HANDOVER_REF
