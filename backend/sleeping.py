"""Explainable time-matched sleeping-cell detection."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from backend.config import INTERVAL_SECONDS, SleepingCellConfig
from backend.incidents import MaintenanceWindow, format_utc_timestamp


@dataclass(frozen=True)
class CellSlotObservation:
    """Processed per-interval observation needed for sleeping-cell evaluation."""

    slot_idx: int
    ts_epoch: int
    avail_sec: int
    volume_bytes: int
    has_prev_counter: bool
    rrc_conn: int
    prb_norm: Optional[float]


@dataclass(frozen=True)
class SleepingRunEvidence:
    """One contiguous qualifying sleeping-cell run."""

    start_epoch: int
    end_epoch: int
    intervals: int
    duration_minutes: int
    previous_day_bytes: int
    current_day_bytes: int
    historical_busy_slots: int
    matched_slots: int
    current_mean_prb: Optional[float]
    historical_mean_prb: Optional[float]
    slot_comparisons: list[dict]


@dataclass(frozen=True)
class SleepingCellSuspect:
    """Aggregated sleeping-cell suspect entry combining all qualifying runs for one cell."""

    cell_id: str
    site_id: str
    vendor: str
    cluster: str
    start_epoch: int
    end_epoch: int
    silent_duration_minutes: int
    qualifying_intervals: int
    previous_day_bytes: int
    current_day_bytes: int
    traffic_reduction_pct: float
    availability_pct: float
    connected_users: int
    historical_busy_slots: int
    matched_slots_count: int
    current_mean_prb: Optional[float]
    historical_mean_prb: Optional[float]
    runs: list[SleepingRunEvidence]
    timeline_slots: list[dict]
    explanation: str


def _mean_optional(values: list[Optional[float]]) -> Optional[float]:
    valid = [v for v in values if v is not None]
    if not valid:
        return None
    return round(sum(valid) / len(valid), 2)


def detect_sleeping_cell(
    cell_id: str,
    site_id: str,
    vendor: str,
    cluster: str,
    observations: list[CellSlotObservation],
    maintenance_windows: list[MaintenanceWindow],
    cfg: SleepingCellConfig,
    day_slots: int = 288,
) -> Optional[SleepingCellSuspect]:
    """Detect sleeping-cell behavior for a single cell comparing Day 2 vs matched Day 1 slots."""
    day1_by_slot: dict[int, CellSlotObservation] = {}
    day2_by_slot: dict[int, CellSlotObservation] = {}

    for obs in observations:
        if 0 <= obs.slot_idx < day_slots:
            day1_by_slot[obs.slot_idx] = obs
        elif day_slots <= obs.slot_idx < 2 * day_slots:
            day2_by_slot[obs.slot_idx] = obs

    if not day2_by_slot:
        return None

    def is_candidate_silent(obs: CellSlotObservation) -> bool:
        if obs.avail_sec != 300:
            return False
        if obs.volume_bytes != 0:
            return False
        if obs.rrc_conn != 0:
            return False
        if not obs.has_prev_counter:
            return False
        for window in maintenance_windows:
            if window.is_active_at(obs.ts_epoch):
                return False
        return True

    # Identify maximal contiguous runs of candidate silent intervals on Day 2 (no missing gaps).
    candidate_runs: list[list[CellSlotObservation]] = []
    current_run: list[CellSlotObservation] = []

    for slot_idx in sorted(day2_by_slot):
        obs = day2_by_slot[slot_idx]
        if is_candidate_silent(obs):
            if current_run and slot_idx == current_run[-1].slot_idx + 1:
                current_run.append(obs)
            else:
                if current_run:
                    candidate_runs.append(current_run)
                current_run = [obs]
        else:
            if current_run:
                candidate_runs.append(current_run)
                current_run = []
    if current_run:
        candidate_runs.append(current_run)

    qualifying_runs: list[SleepingRunEvidence] = []

    for run in candidate_runs:
        if len(run) < cfg.min_consecutive_intervals:
            continue

        matched_hist: list[Optional[CellSlotObservation]] = [
            day1_by_slot.get(obs.slot_idx - day_slots) for obs in run
        ]
        prev_day_bytes = sum(h.volume_bytes for h in matched_hist if h is not None)
        busy_slots = sum(
            1 for h in matched_hist if h is not None and h.volume_bytes > 0
        )
        busy_ratio = busy_slots / len(run)

        if (
            prev_day_bytes < cfg.min_historical_bytes
            or busy_ratio < cfg.min_historical_positive_ratio
        ):
            continue

        slot_comparisons = []
        for obs, hist in zip(run, matched_hist):
            slot_comparisons.append(
                {
                    "slot_idx": obs.slot_idx,
                    "ts_utc": format_utc_timestamp(obs.ts_epoch),
                    "ts_epoch": obs.ts_epoch,
                    "today_bytes": obs.volume_bytes,
                    "yesterday_bytes": hist.volume_bytes if hist is not None else None,
                    "today_prb": obs.prb_norm,
                    "yesterday_prb": hist.prb_norm if hist is not None else None,
                    "avail_sec": obs.avail_sec,
                    "rrc_conn": obs.rrc_conn,
                }
            )

        qualifying_runs.append(
            SleepingRunEvidence(
                start_epoch=run[0].ts_epoch,
                end_epoch=run[-1].ts_epoch + INTERVAL_SECONDS,
                intervals=len(run),
                duration_minutes=len(run) * (INTERVAL_SECONDS // 60),
                previous_day_bytes=prev_day_bytes,
                current_day_bytes=sum(obs.volume_bytes for obs in run),
                historical_busy_slots=busy_slots,
                matched_slots=len(run),
                current_mean_prb=_mean_optional([obs.prb_norm for obs in run]),
                historical_mean_prb=_mean_optional(
                    [h.prb_norm if h is not None else None for h in matched_hist]
                ),
                slot_comparisons=slot_comparisons,
            )
        )

    if not qualifying_runs:
        return None

    first_run = qualifying_runs[0]
    last_run = qualifying_runs[-1]
    total_intervals = sum(r.intervals for r in qualifying_runs)
    total_minutes = sum(r.duration_minutes for r in qualifying_runs)
    total_prev_bytes = sum(r.previous_day_bytes for r in qualifying_runs)
    total_curr_bytes = sum(r.current_day_bytes for r in qualifying_runs)
    total_busy_slots = sum(r.historical_busy_slots for r in qualifying_runs)
    reduction_pct = (
        round(((total_prev_bytes - total_curr_bytes) / total_prev_bytes) * 100.0, 2)
        if total_prev_bytes > 0
        else 0.0
    )

    all_curr_prb = [
        sc["today_prb"] for r in qualifying_runs for sc in r.slot_comparisons
    ]
    all_hist_prb = [
        sc["yesterday_prb"] for r in qualifying_runs for sc in r.slot_comparisons
    ]

    # Build continuous Day-2 timeline spanning [first_run_slot - 6, last_run_slot + 6]
    # so charts show surrounding context and explicit null gaps for missing intervals.
    first_slot = first_run.slot_comparisons[0]["slot_idx"]
    last_slot = last_run.slot_comparisons[-1]["slot_idx"]
    window_start_slot = max(day_slots, first_slot - 6)
    window_end_slot = min(2 * day_slots - 1, last_slot + 6)
    qualifying_slot_set = {
        sc["slot_idx"] for r in qualifying_runs for sc in r.slot_comparisons
    }
    base_day2_epoch = first_run.start_epoch - (first_slot - day_slots) * INTERVAL_SECONDS

    timeline_slots: list[dict] = []
    for s in range(window_start_slot, window_end_slot + 1):
        slot_epoch = base_day2_epoch + (s - day_slots) * INTERVAL_SECONDS
        d2 = day2_by_slot.get(s)
        d1 = day1_by_slot.get(s - day_slots)
        timeline_slots.append(
            {
                "slot_idx": s,
                "ts_utc": format_utc_timestamp(slot_epoch),
                "ts_epoch": slot_epoch,
                "today_bytes": d2.volume_bytes if (d2 is not None and d2.has_prev_counter) else None,
                "yesterday_bytes": d1.volume_bytes if (d1 is not None and d1.has_prev_counter) else None,
                "today_prb": d2.prb_norm if d2 is not None else None,
                "yesterday_prb": d1.prb_norm if d1 is not None else None,
                "today_rrc": d2.rrc_conn if d2 is not None else None,
                "today_avail_sec": d2.avail_sec if d2 is not None else None,
                "in_qualifying_run": s in qualifying_slot_set,
                "missing_today": d2 is None,
                "missing_yesterday": d1 is None,
            }
        )

    prev_gb = round(total_prev_bytes / 1_000_000_000, 4)
    explanation = (
        f"Cell {cell_id} ({vendor}, {cluster}) reported 100% availability (avail_sec=300) "
        f"with 0 connected users and 0 bytes across {len(qualifying_runs)} qualifying run(s) "
        f"totalling {total_minutes} minutes ({total_intervals} intervals) between "
        f"{format_utc_timestamp(first_run.start_epoch)} and "
        f"{format_utc_timestamp(last_run.end_epoch)} outside maintenance windows. "
        f"In the exact time-matched slots 24h earlier, it carried {total_prev_bytes:,} bytes "
        f"({prev_gb:.4f} GB) across {total_busy_slots}/{total_intervals} active intervals "
        f"({round((total_busy_slots / total_intervals) * 100, 1)}%), indicating a "
        f"{reduction_pct:.2f}% traffic drop."
    )

    return SleepingCellSuspect(
        cell_id=cell_id,
        site_id=site_id,
        vendor=vendor,
        cluster=cluster,
        start_epoch=first_run.start_epoch,
        end_epoch=last_run.end_epoch,
        silent_duration_minutes=total_minutes,
        qualifying_intervals=total_intervals,
        previous_day_bytes=total_prev_bytes,
        current_day_bytes=total_curr_bytes,
        traffic_reduction_pct=reduction_pct,
        availability_pct=100.0,
        connected_users=0,
        historical_busy_slots=total_busy_slots,
        matched_slots_count=total_intervals,
        current_mean_prb=_mean_optional(all_curr_prb),
        historical_mean_prb=_mean_optional(all_hist_prb),
        runs=qualifying_runs,
        timeline_slots=timeline_slots,
        explanation=explanation,
    )
