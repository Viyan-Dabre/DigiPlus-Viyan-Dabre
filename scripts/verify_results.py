"""Independent SQLite window-function verification & sleeping-cell sensitivity audit.

This script intentionally avoids importing production analytics modules
(traffic, incidents, sleeping, normalization, workers, pipeline) so every
metric is cross-checked independently from the raw CSV files.
"""

from __future__ import annotations

import csv
import json
import sqlite3
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
PROD_DB_PATH = BASE_DIR / "output" / "signalshift.db"

UTC_TZ = timezone.utc
IST_TZ = timezone(timedelta(hours=5, minutes=30))
INTERVAL_SEC = 300
BYTES_PER_GB = 1_000_000_000

EXPECTED_SUSPECTS = [
    "MH1745-2",
    "MH6468-3",
    "MH6605-1",
    "MH6976-3",
    "MH8393-1",
    "MH9384-2",
]


def parse_utc(ts_str: str) -> int:
    s = ts_str.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    dt = datetime.fromisoformat(s)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC_TZ)
    else:
        dt = dt.astimezone(UTC_TZ)
    return int(dt.timestamp())


def parse_ist_to_utc(ist_str: str) -> int:
    dt = datetime.fromisoformat(ist_str.strip())
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=IST_TZ)
    return int(dt.astimezone(UTC_TZ).timestamp())


def load_production_metrics(prod_db_path: Path) -> dict[str, Any]:
    if not prod_db_path.exists():
        raise FileNotFoundError(
            f"Production SQLite DB not found at {prod_db_path}. Run `python -m backend.pipeline` first."
        )
    conn = sqlite3.connect(str(prod_db_path))
    conn.row_factory = sqlite3.Row
    try:
        kv = {
            row["key"]: json.loads(row["value_json"])
            for row in conn.execute("SELECT key, value_json FROM summary_kv")
        }
        m = kv["pipeline_stats"]["measurements"]
        s = kv["summary"]
        a = kv["answers"]
        return {
            "raw_readings": m["raw_rows_processed"],
            "clean_readings": m["clean_readings"],
            "duplicates_removed": m["duplicates_removed"],
            "unexpected_missing_readings": m["unexpected_missing_readings"],
            "counter_resets": m["counter_resets"],
            "total_traffic_bytes": s["total_traffic_bytes"],
            "total_traffic_gb": s["total_traffic_gb"],
            "mean_prb_pct": s["mean_prb_pct"],
            "qualifying_cell_outages": m["qualifying_cell_outage_periods"],
            "merged_incidents": m["merged_site_incidents"],
            "planned_incidents": s["planned_incidents"],
            "unplanned_incidents": s["unplanned_incidents"],
            "sleeping_cell_ids": a["A5"],
        }
    finally:
        conn.close()


def run_independent_sqlite_verification(
    data_dir: Path,
) -> tuple[dict[str, Any], dict[str, Any]]:
    cells_csv = data_dir / "cells.csv"
    maint_csv = data_dir / "maintenance.csv"
    kpi_csv = data_dir / "kpi_5min.csv"

    with tempfile.TemporaryDirectory(prefix="signalshift_verify_") as tmp_dir:
        db_file = Path(tmp_dir) / "independent.sqlite"
        conn = sqlite3.connect(str(db_file))
        conn.row_factory = sqlite3.Row
        try:
            conn.executescript(
                """
                PRAGMA journal_mode=OFF;
                PRAGMA synchronous=OFF;
                PRAGMA temp_store=MEMORY;

                CREATE TABLE cells (
                    cell_id TEXT PRIMARY KEY,
                    site_id TEXT NOT NULL,
                    cluster TEXT NOT NULL,
                    vendor TEXT NOT NULL,
                    status TEXT NOT NULL,
                    decomm_epoch INTEGER
                );

                CREATE TABLE maintenance (
                    ticket TEXT NOT NULL,
                    site_id TEXT NOT NULL,
                    activity TEXT NOT NULL,
                    start_epoch INTEGER NOT NULL,
                    end_epoch INTEGER NOT NULL
                );

                CREATE TABLE raw_kpi (
                    ingest_seq INTEGER NOT NULL,
                    ts_epoch INTEGER NOT NULL,
                    cell_id TEXT NOT NULL,
                    dl_bytes_total INTEGER NOT NULL,
                    prb_raw TEXT NOT NULL,
                    rrc_conn INTEGER NOT NULL,
                    avail_sec INTEGER NOT NULL
                );
                """
            )

            with cells_csv.open("r", encoding="utf-8", newline="") as fh:
                reader = csv.DictReader(fh)
                conn.executemany(
                    "INSERT INTO cells VALUES (?, ?, ?, ?, ?, ?)",
                    [
                        (
                            r["cell_id"].strip(),
                            r["site_id"].strip(),
                            r["cluster"].strip(),
                            r["vendor"].strip().upper(),
                            r["status"].strip().lower(),
                            parse_utc(r["decommissioned_at"])
                            if (r.get("decommissioned_at") or "").strip()
                            else None,
                        )
                        for r in reader
                    ],
                )

            with maint_csv.open("r", encoding="utf-8", newline="") as fh:
                reader = csv.DictReader(fh)
                conn.executemany(
                    "INSERT INTO maintenance VALUES (?, ?, ?, ?, ?)",
                    [
                        (
                            r["ticket"].strip(),
                            r["site_id"].strip(),
                            r["activity"].strip(),
                            parse_ist_to_utc(r["start_ist"]),
                            parse_ist_to_utc(r["end_ist"]),
                        )
                        for r in reader
                    ],
                )

            # Stream KPI CSV row-by-row into SQLite in bounded batches
            batch: list[tuple[int, int, str, int, str, int, int]] = []
            with kpi_csv.open("r", encoding="utf-8", newline="") as fh:
                reader = csv.reader(fh)
                header = next(reader)
                idx = {name.strip(): i for i, name in enumerate(header)}
                for row in reader:
                    batch.append(
                        (
                            int(row[idx["ingest_seq"]]),
                            parse_utc(row[idx["ts"]]),
                            row[idx["cell_id"]].strip(),
                            int(row[idx["dl_bytes_total"]]),
                            row[idx["prb_util"]].strip(),
                            int(row[idx["rrc_conn"]]),
                            int(row[idx["avail_sec"]]),
                        )
                    )
                    if len(batch) >= 2000:
                        conn.executemany(
                            "INSERT INTO raw_kpi VALUES (?, ?, ?, ?, ?, ?, ?)", batch
                        )
                        batch.clear()
                if batch:
                    conn.executemany(
                        "INSERT INTO raw_kpi VALUES (?, ?, ?, ?, ?, ?, ?)", batch
                    )
                    batch.clear()
            conn.commit()

            raw_readings = int(
                conn.execute("SELECT COUNT(*) FROM raw_kpi").fetchone()[0]
            )

            # Deduplicate using SQL window function ROW_NUMBER() keeping highest ingest_seq
            conn.executescript(
                """
                CREATE TABLE clean_kpi AS
                WITH ranked AS (
                    SELECT
                        r.*,
                        c.site_id,
                        c.cluster,
                        c.vendor,
                        c.decomm_epoch,
                        ROW_NUMBER() OVER (
                            PARTITION BY r.cell_id, r.ts_epoch
                            ORDER BY r.ingest_seq DESC
                        ) AS rn
                    FROM raw_kpi r
                    JOIN cells c ON c.cell_id = r.cell_id
                )
                SELECT
                    ingest_seq, ts_epoch, cell_id, site_id, cluster, vendor,
                    decomm_epoch, dl_bytes_total, prb_raw, rrc_conn, avail_sec
                FROM ranked
                WHERE rn = 1;

                CREATE INDEX idx_clean_cell_ts ON clean_kpi(cell_id, ts_epoch);
                """
            )

            clean_readings = int(
                conn.execute("SELECT COUNT(*) FROM clean_kpi").fetchone()[0]
            )
            duplicates_removed = raw_readings - clean_readings

            # Traffic + resets using LAG() window function
            conn.executescript(
                """
                CREATE TABLE cell_deltas AS
                WITH lagged AS (
                    SELECT
                        cell_id,
                        site_id,
                        vendor,
                        cluster,
                        ts_epoch,
                        decomm_epoch,
                        dl_bytes_total,
                        LAG(dl_bytes_total) OVER (
                            PARTITION BY cell_id ORDER BY ts_epoch ASC
                        ) AS prev_bytes,
                        prb_raw,
                        rrc_conn,
                        avail_sec
                    FROM clean_kpi
                )
                SELECT
                    cell_id,
                    site_id,
                    vendor,
                    cluster,
                    ts_epoch,
                    decomm_epoch,
                    CASE
                        WHEN prev_bytes IS NULL THEN 0
                        WHEN dl_bytes_total >= prev_bytes THEN dl_bytes_total - prev_bytes
                        ELSE dl_bytes_total
                    END AS volume_bytes,
                    CASE WHEN prev_bytes IS NOT NULL THEN 1 ELSE 0 END AS has_prev,
                    CASE
                        WHEN prev_bytes IS NOT NULL AND dl_bytes_total < prev_bytes THEN 1
                        ELSE 0
                    END AS is_reset,
                    CASE
                        WHEN prb_raw = '' THEN NULL
                        WHEN vendor = 'CHARLIE' THEN CAST(prb_raw AS REAL) * 100.0
                        ELSE CAST(prb_raw AS REAL)
                    END AS prb_norm,
                    rrc_conn,
                    avail_sec
                FROM lagged;
                """
            )

            traffic_row = conn.execute(
                """
                SELECT
                    COALESCE(SUM(volume_bytes), 0) AS total_bytes,
                    COALESCE(SUM(is_reset), 0) AS resets,
                    AVG(prb_norm) AS mean_prb
                FROM cell_deltas
                """
            ).fetchone()
            total_traffic_bytes = int(traffic_row["total_bytes"])
            counter_resets = int(traffic_row["resets"])
            total_traffic_gb = round(total_traffic_bytes / BYTES_PER_GB, 2)
            mean_prb_pct = round(float(traffic_row["mean_prb"]), 2)

            # Grid bounds and missing active readings
            bounds = conn.execute(
                "SELECT MIN(ts_epoch) AS min_ts, MAX(ts_epoch) AS max_ts FROM clean_kpi"
            ).fetchone()
            grid_start = int(bounds["min_ts"])
            grid_end = int(bounds["max_ts"])
            total_slots = ((grid_end - grid_start) // INTERVAL_SEC) + 1

            conn.execute("CREATE TABLE slots (slot_idx INTEGER PRIMARY KEY)")
            conn.executemany(
                "INSERT INTO slots VALUES (?)", [(i,) for i in range(total_slots)]
            )

            missing_row = conn.execute(
                """
                WITH expected_grid AS (
                    SELECT
                        c.cell_id,
                        ? + s.slot_idx * ? AS ts_epoch
                    FROM cells c
                    CROSS JOIN slots s
                    WHERE c.decomm_epoch IS NULL OR (? + s.slot_idx * ?) < c.decomm_epoch
                ),
                actual_active AS (
                    SELECT cell_id, ts_epoch
                    FROM clean_kpi
                    WHERE decomm_epoch IS NULL OR ts_epoch < decomm_epoch
                )
                SELECT
                    (SELECT COUNT(*) FROM expected_grid) AS expected_active,
                    (SELECT COUNT(*) FROM actual_active) AS actual_active
                """,
                (grid_start, INTERVAL_SEC, grid_start, INTERVAL_SEC),
            ).fetchone()
            unexpected_missing_readings = int(missing_row["expected_active"]) - int(
                missing_row["actual_active"]
            )

            # Qualifying cell outages via SQL gaps-and-islands
            outage_rows = conn.execute(
                """
                WITH down_slots AS (
                    SELECT
                        cell_id,
                        site_id,
                        ts_epoch,
                        (ts_epoch - ?) / ? AS slot_num,
                        ROW_NUMBER() OVER (
                            PARTITION BY cell_id ORDER BY ts_epoch ASC
                        ) AS rn
                    FROM clean_kpi
                    WHERE avail_sec = 0
                      AND (decomm_epoch IS NULL OR ts_epoch < decomm_epoch)
                ),
                grouped AS (
                    SELECT
                        cell_id,
                        site_id,
                        MIN(ts_epoch) AS start_epoch,
                        MAX(ts_epoch) + ? AS end_epoch,
                        COUNT(*) AS down_intervals
                    FROM down_slots
                    GROUP BY cell_id, site_id, (slot_num - rn)
                    HAVING COUNT(*) >= 2
                )
                SELECT * FROM grouped
                ORDER BY site_id, start_epoch, end_epoch, cell_id
                """,
                (grid_start, INTERVAL_SEC, INTERVAL_SEC),
            ).fetchall()

            qualifying_cell_outages = len(outage_rows)

            # Merge site incidents independently
            by_site: dict[str, list[tuple[int, int, str]]] = {}
            for r in outage_rows:
                by_site.setdefault(r["site_id"], []).append(
                    (int(r["start_epoch"]), int(r["end_epoch"]), r["cell_id"])
                )

            maint_by_site: dict[str, list[tuple[int, int, str]]] = {}
            for r in conn.execute("SELECT site_id, start_epoch, end_epoch, ticket FROM maintenance"):
                maint_by_site.setdefault(r["site_id"], []).append(
                    (int(r["start_epoch"]), int(r["end_epoch"]), r["ticket"])
                )

            merged_incidents = 0
            planned_incidents = 0
            unplanned_incidents = 0

            for site_id, intervals in by_site.items():
                intervals.sort(key=lambda x: (x[0], x[1], x[2]))
                cur_s, cur_e, _ = intervals[0]
                site_merged: list[tuple[int, int]] = []
                for s, e, _ in intervals[1:]:
                    if s < cur_e:
                        if e > cur_e:
                            cur_e = e
                    else:
                        site_merged.append((cur_s, cur_e))
                        cur_s, cur_e = s, e
                site_merged.append((cur_s, cur_e))

                windows = maint_by_site.get(site_id, [])
                for inc_s, inc_e in site_merged:
                    merged_incidents += 1
                    is_planned = any(
                        w_s <= inc_s and inc_e <= w_e for w_s, w_e, _ in windows
                    )
                    if is_planned:
                        planned_incidents += 1
                    else:
                        unplanned_incidents += 1

            # Sleeping-cell independent validation + sensitivity analysis
            sleeping_audit = _audit_sleeping_cells(
                conn=conn,
                grid_start=grid_start,
                total_slots=total_slots,
                maint_by_site=maint_by_site,
            )

            independent = {
                "raw_readings": raw_readings,
                "clean_readings": clean_readings,
                "duplicates_removed": duplicates_removed,
                "unexpected_missing_readings": unexpected_missing_readings,
                "counter_resets": counter_resets,
                "total_traffic_bytes": total_traffic_bytes,
                "total_traffic_gb": total_traffic_gb,
                "mean_prb_pct": mean_prb_pct,
                "qualifying_cell_outages": qualifying_cell_outages,
                "merged_incidents": merged_incidents,
                "planned_incidents": planned_incidents,
                "unplanned_incidents": unplanned_incidents,
                "sleeping_cell_ids": ",".join(
                    sleeping_audit["baseline_suspects"]
                ),
            }
            return independent, sleeping_audit
        finally:
            conn.close()


def _audit_sleeping_cells(
    conn: sqlite3.Connection,
    grid_start: int,
    total_slots: int,
    maint_by_site: dict[str, list[tuple[int, int, str]]],
) -> dict[str, Any]:
    day_slots = total_slots // 2
    by_cell: dict[str, dict[int, tuple[int, int, int, int, int, Optional[int], str]]] = {}
    for row in conn.execute(
        """
        SELECT cell_id, site_id, ts_epoch, decomm_epoch, volume_bytes,
               has_prev, rrc_conn, avail_sec
        FROM cell_deltas
        ORDER BY cell_id, ts_epoch
        """
    ):
        slot_idx = (int(row["ts_epoch"]) - grid_start) // INTERVAL_SEC
        decomm = row["decomm_epoch"]
        if decomm is not None and int(row["ts_epoch"]) >= int(decomm):
            continue
        by_cell.setdefault(row["cell_id"], {})[slot_idx] = (
            int(row["ts_epoch"]),
            int(row["avail_sec"]),
            int(row["volume_bytes"]),
            int(row["rrc_conn"]),
            int(row["has_prev"]),
            int(decomm) if decomm is not None else None,
            row["site_id"],
        )

    def evaluate(min_intervals: int, min_hist_bytes: int) -> dict[str, list[dict[str, Any]]]:
        found: dict[str, list[dict[str, Any]]] = {}
        for cid, slots_map in sorted(by_cell.items()):
            day2_slots = sorted(s for s in slots_map if day_slots <= s < total_slots)
            runs: list[list[int]] = []
            cur: list[int] = []
            for s in day2_slots:
                ts_ep, avail, vol, rrc, has_prev, _, site_id = slots_map[s]
                in_maint = any(
                    w_s <= ts_ep < w_e for w_s, w_e, _ in maint_by_site.get(site_id, [])
                )
                silent = (
                    avail == 300
                    and vol == 0
                    and rrc == 0
                    and has_prev == 1
                    and not in_maint
                )
                if silent:
                    if cur and s == cur[-1] + 1:
                        cur.append(s)
                    else:
                        if cur:
                            runs.append(cur)
                        cur = [s]
                else:
                    if cur:
                        runs.append(cur)
                        cur = []
            if cur:
                runs.append(cur)

            cell_evidence: list[dict[str, Any]] = []
            for run in runs:
                if len(run) < min_intervals:
                    continue
                hist_bytes = 0
                hist_busy = 0
                for s in run:
                    h = slots_map.get(s - day_slots)
                    if h is not None:
                        hist_bytes += h[2]
                        if h[2] > 0:
                            hist_busy += 1
                busy_ratio = hist_busy / len(run)
                if hist_bytes >= min_hist_bytes and busy_ratio >= 0.80:
                    cell_evidence.append(
                        {
                            "start_slot": run[0],
                            "end_slot": run[-1],
                            "intervals": len(run),
                            "duration_min": len(run) * 5,
                            "hist_bytes": hist_bytes,
                            "hist_busy": hist_busy,
                            "busy_ratio": round(busy_ratio, 4),
                            "all_avail_300": all(slots_map[s][1] == 300 for s in run),
                            "all_vol_0": all(slots_map[s][2] == 0 for s in run),
                            "all_rrc_0": all(slots_map[s][3] == 0 for s in run),
                            "no_missing_gap": all(
                                run[i] == run[i - 1] + 1 for i in range(1, len(run))
                            ),
                        }
                    )
            if cell_evidence:
                found[cid] = cell_evidence
        return found

    baseline = evaluate(min_intervals=6, min_hist_bytes=100_000_000)

    sensitivity: list[dict[str, Any]] = []
    for dur_min, slots_req in [(20, 4), (30, 6), (45, 9)]:
        for mb, bytes_req in [(50, 50_000_000), (100, 100_000_000), (250, 250_000_000)]:
            res = evaluate(min_intervals=slots_req, min_hist_bytes=bytes_req)
            sensitivity.append(
                {
                    "duration_minutes": dur_min,
                    "historical_mb": mb,
                    "count": len(res),
                    "cell_ids": sorted(res.keys()),
                }
            )

    return {
        "baseline_suspects": sorted(baseline.keys()),
        "baseline_evidence": baseline,
        "sensitivity": sensitivity,
    }


def main() -> int:
    prod = load_production_metrics(PROD_DB_PATH)
    indep, sleeping_audit = run_independent_sqlite_verification(DATA_DIR)

    metrics = [
        ("Raw readings", "raw_readings"),
        ("Clean readings", "clean_readings"),
        ("Duplicates removed", "duplicates_removed"),
        ("Unexpected missing readings", "unexpected_missing_readings"),
        ("Counter resets", "counter_resets"),
        ("Total traffic bytes", "total_traffic_bytes"),
        ("Total traffic GB", "total_traffic_gb"),
        ("Mean PRB (%)", "mean_prb_pct"),
        ("Qualifying cell outages", "qualifying_cell_outages"),
        ("Merged incidents", "merged_incidents"),
        ("Planned incidents", "planned_incidents"),
        ("Unplanned incidents", "unplanned_incidents"),
        ("Sleeping-cell IDs (A5)", "sleeping_cell_ids"),
    ]

    all_match = True
    print(f"{'Metric':<30} | {'Production':<20} | {'Independent':<20} | Match")
    print("-" * 82)
    for label, key in metrics:
        p_val = prod[key]
        i_val = indep[key]
        matched = p_val == i_val
        if not matched:
            all_match = False
        print(f"{label:<30} | {str(p_val):<20} | {str(i_val):<20} | {'PASS' if matched else 'FAIL'}")

    print("\nSleeping-Cell Evidence Verification (6 Baseline Suspects):")
    for cid in sleeping_audit["baseline_suspects"]:
        runs = sleeping_audit["baseline_evidence"][cid]
        total_min = sum(r["duration_min"] for r in runs)
        total_hist_mb = sum(r["hist_bytes"] for r in runs) / 1_000_000
        total_busy = sum(r["hist_busy"] for r in runs)
        total_slots = sum(r["intervals"] for r in runs)
        checks_ok = all(
            r["all_avail_300"] and r["all_vol_0"] and r["all_rrc_0"] and r["no_missing_gap"]
            for r in runs
        )
        print(
            f"  - {cid}: {len(runs)} run(s), {total_min} min, "
            f"Day-1={total_hist_mb:.2f} MB, busy={total_busy}/{total_slots}, "
            f"criteria_ok={checks_ok}"
        )

    if sleeping_audit["baseline_suspects"] != EXPECTED_SUSPECTS:
        print("FAIL: Sleeping-cell suspects do not match expected set!")
        all_match = False

    print("\nSleeping-Cell Sensitivity Matrix:")
    print(f"{'Min Duration':<14} | {'Hist Threshold':<15} | {'Count':<6} | Cell IDs")
    print("-" * 82)
    for row in sleeping_audit["sensitivity"]:
        print(
            f"{str(row['duration_minutes']) + ' min':<14} | "
            f"{str(row['historical_mb']) + ' MB':<15} | "
            f"{row['count']:<6} | "
            f"{', '.join(row['cell_ids'])}"
        )

    return 0 if all_match else 1


if __name__ == "__main__":
    sys.exit(main())
