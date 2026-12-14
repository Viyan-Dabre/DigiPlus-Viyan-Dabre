"""Unit tests for sleeping-cell detection."""

from __future__ import annotations

from backend.config import INTERVAL_SECONDS, SleepingCellConfig
from backend.incidents import MaintenanceWindow, parse_utc_timestamp
from backend.sleeping import CellSlotObservation, detect_sleeping_cell


def _build_two_day_obs(
    day1_volumes: dict[int, int],
    day2_volumes: dict[int, int],
    day2_avail: int = 300,
    day2_rrc: int = 0,
    missing_day2_slots: set[int] | None = None,
) -> list[CellSlotObservation]:
    base = parse_utc_timestamp("2026-12-07T00:00:00Z")
    missing_day2_slots = missing_day2_slots or set()
    obs: list[CellSlotObservation] = []
    for s in range(288):
        vol = day1_volumes.get(s, 0)
        obs.append(
            CellSlotObservation(
                slot_idx=s,
                ts_epoch=base + s * INTERVAL_SECONDS,
                avail_sec=300,
                volume_bytes=vol,
                has_prev_counter=(s > 0),
                rrc_conn=10 if vol > 0 else 0,
                prb_norm=25.0 if vol > 0 else 1.0,
            )
        )
    for s in range(288, 576):
        if s in missing_day2_slots:
            continue
        vol = day2_volumes.get(s, 10_000_000)
        obs.append(
            CellSlotObservation(
                slot_idx=s,
                ts_epoch=base + s * INTERVAL_SECONDS,
                avail_sec=day2_avail,
                volume_bytes=vol,
                has_prev_counter=True,
                rrc_conn=day2_rrc if vol == 0 else 10,
                prb_norm=1.0 if vol == 0 else 25.0,
            )
        )
    return obs


def test_naturally_quiet_cell_is_not_flagged_as_sleeping() -> None:
    # Both day 1 and day 2 have zero traffic at slots 10..20 (288+10..288+20)
    day1 = {s: 30_000_000 for s in range(288) if not (10 <= s < 20)}
    day2 = {s: 0 for s in range(298, 308)}
    obs = _build_two_day_obs(day1, day2)
    suspect = detect_sleeping_cell(
        "C1-1", "C1", "ALPHA", "CL-01", obs, [], SleepingCellConfig()
    )
    assert suspect is None


def test_unexpected_sustained_sleeping_cell_is_detected() -> None:
    day1 = {s: 30_000_000 for s in range(288)}
    # 8 consecutive silent intervals on Day 2 (slots 350..357 = 40 min)
    day2 = {s: 0 for s in range(350, 358)}
    obs = _build_two_day_obs(day1, day2)
    suspect = detect_sleeping_cell(
        "C1-1", "C1", "ALPHA", "CL-01", obs, [], SleepingCellConfig()
    )
    assert suspect is not None
    assert suspect.cell_id == "C1-1"
    assert suspect.silent_duration_minutes == 40
    assert suspect.previous_day_bytes == 8 * 30_000_000
    assert suspect.current_day_bytes == 0
    assert suspect.traffic_reduction_pct == 100.0
    assert len(suspect.runs) == 1


def test_maintenance_window_suppresses_sleeping_cell() -> None:
    day1 = {s: 30_000_000 for s in range(288)}
    day2 = {s: 0 for s in range(350, 358)}
    obs = _build_two_day_obs(day1, day2)
    base = parse_utc_timestamp("2026-12-07T00:00:00Z")
    maint = [
        MaintenanceWindow(
            ticket="CHG-999",
            site_id="C1",
            activity="Upgrade",
            start_utc_epoch=base + 348 * INTERVAL_SECONDS,
            end_utc_epoch=base + 360 * INTERVAL_SECONDS,
            start_ist="x",
            end_ist="y",
        )
    ]
    suspect = detect_sleeping_cell(
        "C1-1", "C1", "ALPHA", "CL-01", obs, maint, SleepingCellConfig()
    )
    assert suspect is None


def test_missing_interval_splits_sleeping_run() -> None:
    day1 = {s: 30_000_000 for s in range(288)}
    # 4 silent, 1 missing (354), 4 silent -> neither run hits 6 consecutive intervals
    day2 = {s: 0 for s in range(350, 359) if s != 354}
    obs = _build_two_day_obs(day1, day2, missing_day2_slots={354})
    suspect = detect_sleeping_cell(
        "C1-1", "C1", "ALPHA", "CL-01", obs, [], SleepingCellConfig()
    )
    assert suspect is None


def test_maintenance_window_interrupting_silent_run_splits_below_threshold() -> None:
    day1 = {s: 30_000_000 for s in range(288)}
    # 9 consecutive silent slots (350..358), but slot 354 falls inside maintenance -> two runs of 4 (< 6)
    day2 = {s: 0 for s in range(350, 359)}
    obs = _build_two_day_obs(day1, day2)
    base = parse_utc_timestamp("2026-12-07T00:00:00Z")
    maint = [
        MaintenanceWindow(
            ticket="CHG-MID",
            site_id="C1",
            activity="Patch",
            start_utc_epoch=base + 354 * INTERVAL_SECONDS,
            end_utc_epoch=base + 355 * INTERVAL_SECONDS,
            start_ist="x",
            end_ist="y",
        )
    ]
    suspect = detect_sleeping_cell(
        "C1-1", "C1", "ALPHA", "CL-01", obs, maint, SleepingCellConfig()
    )
    assert suspect is None
