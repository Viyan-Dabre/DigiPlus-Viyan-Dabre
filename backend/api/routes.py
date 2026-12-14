"""FastAPI routes exposing SignalShift analytics from SQLite."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Literal, Optional

from fastapi import APIRouter, HTTPException, Query, Request

from backend.api.responses import api_envelope
from backend.incidents import parse_utc_timestamp
from backend.storage import get_connection, load_kv

router = APIRouter(prefix="/api")

HEATMAP_LEGEND = [
    {"code": "G", "label": "Fully available", "color": "#16a34a"},
    {"code": "T", "label": "Partially available", "color": "#0d9488"},
    {"code": "R", "label": "Unplanned outage", "color": "#dc2626"},
    {"code": "B", "label": "Planned outage", "color": "#2563eb"},
    {"code": "A", "label": "Sleeping-cell suspect", "color": "#d97706"},
    {"code": "M", "label": "Missing reading", "color": "#cbd5e1"},
    {"code": "D", "label": "Decommissioned", "color": "#334155"},
    {"code": "P", "label": "Isolated down interval", "color": "#7c3aed"},
]


def _db_conn(request: Request) -> sqlite3.Connection:
    db_path: Path = request.app.state.db_path
    is_prod: bool = bool(getattr(request.app.state, "is_production", False))
    if not db_path.exists():
        raise HTTPException(
            status_code=503,
            detail="Analytics database is unavailable.",
        )
    return get_connection(db_path, read_only=is_prod)


def _deserialize_incident(row: sqlite3.Row) -> dict:
    return {
        "incident_id": row["incident_id"],
        "site_id": row["site_id"],
        "cluster": row["cluster"],
        "vendor": row["vendor"],
        "start_epoch": row["start_epoch"],
        "end_epoch": row["end_epoch"],
        "start_utc": row["start_utc"],
        "end_utc": row["end_utc"],
        "start_ist": row["start_ist"],
        "end_ist": row["end_ist"],
        "duration_minutes": row["duration_minutes"],
        "affected_cells": json.loads(row["affected_cells_json"]),
        "affected_cell_count": row["affected_cell_count"],
        "classification": row["classification"],
        "maintenance_ticket": row["maintenance_ticket"],
        "maintenance_activity": row["maintenance_activity"],
        "classification_reason": row["classification_reason"],
        "evidence": json.loads(row["evidence_json"]),
    }


def _deserialize_sleeping(row: sqlite3.Row) -> dict:
    return {
        "cell_id": row["cell_id"],
        "site_id": row["site_id"],
        "vendor": row["vendor"],
        "cluster": row["cluster"],
        "start_epoch": row["start_epoch"],
        "end_epoch": row["end_epoch"],
        "start_utc": row["start_utc"],
        "end_utc": row["end_utc"],
        "start_ist": row["start_ist"],
        "end_ist": row["end_ist"],
        "silent_duration_minutes": row["silent_duration_minutes"],
        "qualifying_intervals": row["qualifying_intervals"],
        "previous_day_bytes": row["previous_day_bytes"],
        "current_day_bytes": row["current_day_bytes"],
        "traffic_reduction_pct": row["traffic_reduction_pct"],
        "availability_pct": row["availability_pct"],
        "connected_users": row["connected_users"],
        "historical_busy_slots": row["historical_busy_slots"],
        "matched_slots_count": row["matched_slots_count"],
        "current_mean_prb": row["current_mean_prb"],
        "historical_mean_prb": row["historical_mean_prb"],
        "runs": json.loads(row["runs_json"]),
        "timeline_slots": json.loads(row["timeline_slots_json"]),
        "explanation": row["explanation"],
    }


@router.get("/health")
def get_health(request: Request):
    db_path: Path = request.app.state.db_path
    is_prod: bool = bool(getattr(request.app.state, "is_production", False))
    env_name: str = getattr(request.app.state, "app_env", "development")

    db_ready = False
    if db_path.exists():
        try:
            conn = get_connection(db_path, read_only=is_prod)
            try:
                for tbl in (
                    "summary_kv",
                    "cells",
                    "traffic_series",
                    "incidents",
                    "sleeping_cells",
                ):
                    conn.execute(f"SELECT 1 FROM {tbl} LIMIT 1").fetchone()
                db_ready = True
            finally:
                conn.close()
        except sqlite3.Error:
            db_ready = False

    if is_prod and not db_ready:
        raise HTTPException(
            status_code=503,
            detail="Production analytics snapshot is unavailable.",
        )

    return api_envelope(
        {
            "status": "ok" if db_ready else "degraded",
            "service": "SignalShift",
            "environment": env_name,
            "database_ready": db_ready,
        }
    )


@router.get("/summary")
def get_summary(request: Request):
    conn = _db_conn(request)
    try:
        summary = load_kv(conn, "summary", {})
        longest_rows = conn.execute(
            """
            SELECT * FROM incidents
            WHERE classification = 'unplanned'
            ORDER BY duration_minutes DESC, start_epoch ASC, site_id ASC
            LIMIT 8
            """
        ).fetchall()
        sleeping_rows = conn.execute(
            """
            SELECT cell_id, site_id, vendor, cluster, start_utc, end_utc,
                   start_ist, end_ist, silent_duration_minutes,
                   previous_day_bytes, current_day_bytes, traffic_reduction_pct
            FROM sleeping_cells
            ORDER BY cell_id ASC
            """
        ).fetchall()
        vendor_rows = conn.execute(
            """
            SELECT vendor, COUNT(*) AS cell_count,
                   ROUND(SUM(total_bytes) / 1000000000.0, 2) AS total_gb,
                   ROUND(AVG(completeness_pct), 2) AS avg_completeness_pct
            FROM cells
            GROUP BY vendor
            ORDER BY vendor ASC
            """
        ).fetchall()
        cluster_rows = conn.execute(
            """
            SELECT DISTINCT cluster FROM cells ORDER BY cluster ASC
            """
        ).fetchall()

        return api_envelope(
            {
                "summary": summary,
                "longest_unplanned_incidents": [
                    _deserialize_incident(r) for r in longest_rows
                ],
                "sleeping_summary": [dict(r) for r in sleeping_rows],
                "vendor_breakdown": [dict(r) for r in vendor_rows],
                "filters": {
                    "vendors": [r["vendor"] for r in vendor_rows],
                    "clusters": [r["cluster"] for r in cluster_rows],
                },
            }
        )
    finally:
        conn.close()


@router.get("/answers")
def get_answers(request: Request):
    conn = _db_conn(request)
    try:
        answers = load_kv(conn, "answers", {})
        return api_envelope({"answers": answers})
    finally:
        conn.close()


def _parse_query_timestamp(ts_str: str) -> int:
    try:
        return parse_utc_timestamp(ts_str)
    except ValueError as exc:
        raise HTTPException(
            status_code=422,
            detail="Invalid timestamp query parameter; expected ISO-8601 UTC format.",
        ) from exc


@router.get("/traffic")
def get_traffic(
    request: Request,
    start: Optional[str] = Query(default=None, description="Optional UTC ISO start filter"),
    end: Optional[str] = Query(default=None, description="Optional UTC ISO end filter"),
):
    conn = _db_conn(request)
    try:
        clauses: list[str] = []
        params: list[int] = []
        if start:
            clauses.append("ts_epoch >= ?")
            params.append(_parse_query_timestamp(start))
        if end:
            clauses.append("ts_epoch <= ?")
            params.append(_parse_query_timestamp(end))

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = conn.execute(
            f"SELECT * FROM traffic_series {where_sql} ORDER BY slot_idx ASC",
            params,
        ).fetchall()
        series = [dict(r) for r in rows]
        total_bytes = sum(item["bytes"] for item in series)
        return api_envelope(
            {
                "series": series,
                "count": len(series),
                "total_bytes": total_bytes,
                "total_gb": round(total_bytes / 1_000_000_000, 2),
            }
        )
    finally:
        conn.close()


@router.get("/incidents")
def get_incidents(
    request: Request,
    classification: Optional[Literal["all", "planned", "unplanned"]] = Query(default="all"),
    vendor: Optional[str] = Query(default=None),
    cluster: Optional[str] = Query(default=None),
    site_id: Optional[str] = Query(default=None),
    search: Optional[str] = Query(default=None),
    start: Optional[str] = Query(default=None),
    end: Optional[str] = Query(default=None),
    sort_by: Literal["start_epoch", "duration_minutes", "affected_cell_count"] = Query(
        default="start_epoch"
    ),
    order: Literal["asc", "desc"] = Query(default="asc"),
):
    conn = _db_conn(request)
    try:
        clauses: list[str] = []
        params: list[object] = []

        if classification and classification != "all":
            clauses.append("classification = ?")
            params.append(classification)
        if vendor and vendor.upper() != "ALL":
            clauses.append("vendor = ?")
            params.append(vendor.upper())
        if cluster and cluster.upper() != "ALL":
            clauses.append("cluster = ?")
            params.append(cluster)
        if site_id:
            clauses.append("UPPER(site_id) LIKE ?")
            params.append(f"%{site_id.strip().upper()}%")
        if search:
            q = f"%{search.strip().upper()}%"
            clauses.append(
                "(UPPER(site_id) LIKE ? OR UPPER(affected_cells_json) LIKE ? OR UPPER(incident_id) LIKE ? OR UPPER(COALESCE(maintenance_ticket, '')) LIKE ?)"
            )
            params.extend([q, q, q, q])
        if start:
            clauses.append("end_epoch > ?")
            params.append(_parse_query_timestamp(start))
        if end:
            clauses.append("start_epoch < ?")
            params.append(_parse_query_timestamp(end))

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        order_col = {
            "start_epoch": "start_epoch",
            "duration_minutes": "duration_minutes",
            "affected_cell_count": "affected_cell_count",
        }[sort_by]
        order_dir = "DESC" if order == "desc" else "ASC"

        rows = conn.execute(
            f"SELECT * FROM incidents {where_sql} ORDER BY {order_col} {order_dir}, incident_id ASC",
            params,
        ).fetchall()
        items = [_deserialize_incident(r) for r in rows]

        all_counts = conn.execute(
            """
            SELECT classification, COUNT(*) AS cnt
            FROM incidents
            GROUP BY classification
            """
        ).fetchall()
        counts_map = {r["classification"]: r["cnt"] for r in all_counts}

        return api_envelope(
            {
                "incidents": items,
                "count": len(items),
                "totals": {
                    "all": sum(counts_map.values()),
                    "planned": counts_map.get("planned", 0),
                    "unplanned": counts_map.get("unplanned", 0),
                },
            }
        )
    finally:
        conn.close()


@router.get("/incidents/{incident_id}")
def get_incident_detail(incident_id: str, request: Request):
    conn = _db_conn(request)
    try:
        row = conn.execute(
            "SELECT * FROM incidents WHERE UPPER(incident_id) = ?",
            (incident_id.strip().upper(),),
        ).fetchone()
        if row is None:
            raise HTTPException(
                status_code=404,
                detail=f"Incident {incident_id!r} not found",
            )
        return api_envelope({"incident": _deserialize_incident(row)})
    finally:
        conn.close()


@router.get("/heatmap")
def get_heatmap(
    request: Request,
    search: Optional[str] = Query(default=None),
    site: Optional[str] = Query(default=None),
    vendor: Optional[str] = Query(default=None),
    cluster: Optional[str] = Query(default=None),
):
    conn = _db_conn(request)
    try:
        grid_meta = load_kv(conn, "grid_meta", {})
        clauses: list[str] = []
        params: list[object] = []

        if search:
            q = f"%{search.strip().upper()}%"
            clauses.append("(UPPER(cell_id) LIKE ? OR UPPER(site_id) LIKE ?)")
            params.extend([q, q])
        if site:
            clauses.append("UPPER(site_id) LIKE ?")
            params.append(f"%{site.strip().upper()}%")
        if vendor and vendor.upper() != "ALL":
            clauses.append("vendor = ?")
            params.append(vendor.upper())
        if cluster and cluster.upper() != "ALL":
            clauses.append("cluster = ?")
            params.append(cluster)

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = conn.execute(
            f"""
            SELECT cell_id, site_id, cluster, vendor, band_mhz, status,
                   completeness_pct, is_sleeping_suspect, heatmap_row
            FROM cells
            {where_sql}
            ORDER BY cell_id ASC
            """,
            params,
        ).fetchall()

        cells = [
            {
                "cell_id": r["cell_id"],
                "site_id": r["site_id"],
                "cluster": r["cluster"],
                "vendor": r["vendor"],
                "band_mhz": r["band_mhz"],
                "status": r["status"],
                "completeness_pct": r["completeness_pct"],
                "is_sleeping_suspect": bool(r["is_sleeping_suspect"]),
                "heatmap_row": r["heatmap_row"],
            }
            for r in rows
        ]
        return api_envelope(
            {
                "grid": {
                    "total_slots": grid_meta.get("total_slots", 0),
                    "interval_seconds": grid_meta.get("interval_seconds", 300),
                    "slot_timestamps_utc": grid_meta.get("slot_timestamps_utc", []),
                    "slot_timestamps_ist": grid_meta.get("slot_timestamps_ist", []),
                },
                "legend": HEATMAP_LEGEND,
                "cell_count": len(cells),
                "cells": cells,
            }
        )
    finally:
        conn.close()


@router.get("/sleeping-cells")
def get_sleeping_cells(
    request: Request,
    vendor: Optional[str] = Query(default=None),
    cluster: Optional[str] = Query(default=None),
    search: Optional[str] = Query(default=None),
):
    conn = _db_conn(request)
    try:
        clauses: list[str] = []
        params: list[object] = []

        if vendor and vendor.upper() != "ALL":
            clauses.append("vendor = ?")
            params.append(vendor.upper())
        if cluster and cluster.upper() != "ALL":
            clauses.append("cluster = ?")
            params.append(cluster)
        if search:
            q = f"%{search.strip().upper()}%"
            clauses.append("(UPPER(cell_id) LIKE ? OR UPPER(site_id) LIKE ?)")
            params.extend([q, q])

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = conn.execute(
            f"SELECT * FROM sleeping_cells {where_sql} ORDER BY cell_id ASC",
            params,
        ).fetchall()
        suspects = [_deserialize_sleeping(r) for r in rows]
        return api_envelope(
            {
                "suspects": suspects,
                "count": len(suspects),
            }
        )
    finally:
        conn.close()


@router.get("/cells/{cell_id}")
def get_cell_detail(cell_id: str, request: Request):
    conn = _db_conn(request)
    try:
        row = conn.execute(
            "SELECT * FROM cells WHERE UPPER(cell_id) = ?",
            (cell_id.strip().upper(),),
        ).fetchone()
        if row is None:
            raise HTTPException(
                status_code=404,
                detail=f"Cell {cell_id!r} not found",
            )
        cell_dict = {
            "cell_id": row["cell_id"],
            "site_id": row["site_id"],
            "cluster": row["cluster"],
            "vendor": row["vendor"],
            "band_mhz": row["band_mhz"],
            "status": row["status"],
            "decommissioned_at_utc": row["decommissioned_at_utc"],
            "expected_retired": row["expected_retired"],
            "expected_active": row["expected_active"],
            "actual_unique": row["actual_unique"],
            "actual_active_readings": row["actual_active_readings"],
            "missing_readings": row["missing_readings"],
            "completeness_pct": row["completeness_pct"],
            "total_bytes": row["total_bytes"],
            "total_gb": row["total_gb"],
            "counter_resets": row["counter_resets"],
            "mean_prb": row["mean_prb"],
            "empty_prb_count": row["empty_prb_count"],
            "down_intervals": row["down_intervals"],
            "isolated_down_intervals": row["isolated_down_intervals"],
            "is_sleeping_suspect": bool(row["is_sleeping_suspect"]),
            "heatmap_row": row["heatmap_row"],
        }

        inc_rows = conn.execute(
            "SELECT * FROM incidents WHERE site_id = ? ORDER BY start_epoch ASC",
            (row["site_id"],),
        ).fetchall()
        cell_incidents = [
            _deserialize_incident(ir)
            for ir in inc_rows
            if row["cell_id"] in json.loads(ir["affected_cells_json"])
        ]

        sleep_row = conn.execute(
            "SELECT * FROM sleeping_cells WHERE cell_id = ?",
            (row["cell_id"],),
        ).fetchone()
        sleeping_detail = _deserialize_sleeping(sleep_row) if sleep_row else None

        return api_envelope(
            {
                "cell": cell_dict,
                "incidents": cell_incidents,
                "sleeping_detail": sleeping_detail,
            }
        )
    finally:
        conn.close()


@router.get("/pipeline/stats")
def get_pipeline_stats(request: Request):
    conn = _db_conn(request)
    try:
        stats = load_kv(conn, "pipeline_stats", {})
        maintenance = load_kv(conn, "maintenance_windows", [])
        return api_envelope(
            {
                "pipeline_stats": stats,
                "maintenance_windows": maintenance,
            }
        )
    finally:
        conn.close()


@router.get("/change-request")
def get_change_request(request: Request):
    conn = _db_conn(request)
    try:
        cr = load_kv(
            conn,
            "change_request",
            {
                "applied": False,
                "min_down_intervals_before": 2,
                "min_down_intervals_after": None,
            },
        )
        return api_envelope({"change_request": cr})
    finally:
        conn.close()
