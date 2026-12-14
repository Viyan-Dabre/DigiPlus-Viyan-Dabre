"""Down-cell detection, site-level incident merging, and IST-to-UTC maintenance classification."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Iterable, Optional

from backend.config import INTERVAL_SECONDS, IST_TZ, UTC_TZ


def parse_utc_timestamp(ts_str: str) -> int:
    """Parse a UTC ISO-8601 timestamp string into integer Unix epoch seconds."""
    cleaned = ts_str.strip()
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    dt = datetime.fromisoformat(cleaned)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC_TZ)
    else:
        dt = dt.astimezone(UTC_TZ)
    return int(dt.timestamp())


def format_utc_timestamp(epoch_sec: int) -> str:
    """Format integer Unix epoch seconds as an ISO-8601 UTC string with Z suffix."""
    return datetime.fromtimestamp(epoch_sec, tz=UTC_TZ).strftime("%Y-%m-%dT%H:%M:%SZ")


def format_ist_timestamp(epoch_sec: int) -> str:
    """Format integer Unix epoch seconds as an ISO-8601 IST (+05:30) string."""
    return datetime.fromtimestamp(epoch_sec, tz=IST_TZ).strftime("%Y-%m-%dT%H:%M:%S+05:30")


def parse_ist_to_utc_epoch(ist_str: str) -> int:
    """Convert an IST timestamp string (UTC+05:30) to UTC Unix epoch seconds."""
    cleaned = ist_str.strip()
    dt = datetime.fromisoformat(cleaned)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=IST_TZ)
    dt_utc = dt.astimezone(UTC_TZ)
    return int(dt_utc.timestamp())


@dataclass(frozen=True)
class MaintenanceWindow:
    """Approved maintenance window converted to UTC epoch boundaries."""

    ticket: str
    site_id: str
    activity: str
    start_utc_epoch: int
    end_utc_epoch: int
    start_ist: str
    end_ist: str

    def contains_incident(self, start_epoch: int, end_epoch: int) -> bool:
        """Return True iff this window completely contains [start_epoch, end_epoch)."""
        return self.start_utc_epoch <= start_epoch and end_epoch <= self.end_utc_epoch

    def overlaps_interval(self, start_epoch: int, end_epoch: int) -> bool:
        """Return True iff this window has any overlap with [start_epoch, end_epoch)."""
        return start_epoch < self.end_utc_epoch and end_epoch > self.start_utc_epoch

    def is_active_at(self, ts_epoch: int) -> bool:
        """Return True iff the 5-minute interval starting at ts_epoch falls inside the window."""
        return self.start_utc_epoch <= ts_epoch < self.end_utc_epoch


@dataclass(frozen=True)
class CellOutagePeriod:
    """Qualifying single-cell outage period (2+ consecutive down intervals)."""

    cell_id: str
    site_id: str
    cluster: str
    vendor: str
    start_epoch: int
    end_epoch: int
    down_intervals: int


@dataclass
class CellOutageDetector:
    """Streaming state machine detecting consecutive down intervals for one cell."""

    cell_id: str
    site_id: str
    cluster: str
    vendor: str
    min_down_intervals: int = 2
    down_intervals_total: int = 0
    isolated_down_epochs: list[int] = field(default_factory=list)
    non_qualifying_down_epochs: list[int] = field(default_factory=list)
    all_down_runs: list[CellOutagePeriod] = field(default_factory=list)
    qualifying_outages: list[CellOutagePeriod] = field(default_factory=list)
    _run_start: Optional[int] = None
    _run_last: Optional[int] = None
    _run_len: int = 0

    def _flush_run(self) -> None:
        if self._run_len == 0 or self._run_start is None or self._run_last is None:
            return
        period = CellOutagePeriod(
            cell_id=self.cell_id,
            site_id=self.site_id,
            cluster=self.cluster,
            vendor=self.vendor,
            start_epoch=self._run_start,
            end_epoch=self._run_last + INTERVAL_SECONDS,
            down_intervals=self._run_len,
        )
        self.all_down_runs.append(period)
        if self._run_len == 1:
            self.isolated_down_epochs.append(self._run_start)
        if self._run_len < self.min_down_intervals:
            for ep in range(
                self._run_start, self._run_last + INTERVAL_SECONDS, INTERVAL_SECONDS
            ):
                self.non_qualifying_down_epochs.append(ep)
        else:
            self.qualifying_outages.append(period)
        self._run_start = None
        self._run_last = None
        self._run_len = 0

    def process(self, ts_epoch: int, avail_sec: int) -> None:
        """Process one chronological active reading for this cell."""
        if avail_sec == 0:
            self.down_intervals_total += 1
            if (
                self._run_last is not None
                and ts_epoch == self._run_last + INTERVAL_SECONDS
            ):
                self._run_last = ts_epoch
                self._run_len += 1
            else:
                self._flush_run()
                self._run_start = ts_epoch
                self._run_last = ts_epoch
                self._run_len = 1
        else:
            self._flush_run()

    def finalize(self) -> None:
        """Flush any open down run at end of stream."""
        self._flush_run()


@dataclass
class MergedIncident:
    """Merged site-level outage incident with maintenance classification."""

    incident_id: str
    site_id: str
    cluster: str
    vendor: str
    start_epoch: int
    end_epoch: int
    duration_minutes: int
    affected_cells: list[str]
    affected_cell_count: int
    classification: str  # "planned" or "unplanned"
    maintenance_ticket: Optional[str]
    maintenance_activity: Optional[str]
    classification_reason: str
    cell_outages: list[CellOutagePeriod]


def merge_site_incidents(
    cell_outages: Iterable[CellOutagePeriod],
    maintenance_by_site: dict[str, list[MaintenanceWindow]],
) -> list[MergedIncident]:
    """Group qualifying cell outages by site, merge overlapping intervals, and classify."""
    by_site: dict[str, list[CellOutagePeriod]] = {}
    for outage in cell_outages:
        by_site.setdefault(outage.site_id, []).append(outage)

    raw_merged: list[tuple[str, str, str, int, int, list[CellOutagePeriod]]] = []

    for site_id, outages in by_site.items():
        outages_sorted = sorted(
            outages, key=lambda o: (o.start_epoch, o.end_epoch, o.cell_id)
        )
        cur_start = outages_sorted[0].start_epoch
        cur_end = outages_sorted[0].end_epoch
        cur_group: list[CellOutagePeriod] = [outages_sorted[0]]
        cluster = outages_sorted[0].cluster
        vendor = outages_sorted[0].vendor

        for outage in outages_sorted[1:]:
            # Half-open [start, end): strictly overlapping iff next_start < cur_end.
            # Adjacent touching ranges (next_start == cur_end) must NOT merge.
            if outage.start_epoch < cur_end:
                cur_end = max(cur_end, outage.end_epoch)
                cur_group.append(outage)
            else:
                raw_merged.append(
                    (site_id, cluster, vendor, cur_start, cur_end, cur_group)
                )
                cur_start = outage.start_epoch
                cur_end = outage.end_epoch
                cur_group = [outage]

        raw_merged.append((site_id, cluster, vendor, cur_start, cur_end, cur_group))

    raw_merged.sort(key=lambda item: (item[3], item[0]))

    incidents: list[MergedIncident] = []
    for idx, (site_id, cluster, vendor, start_ep, end_ep, group) in enumerate(
        raw_merged, start=1
    ):
        site_windows = maintenance_by_site.get(site_id, [])
        containing_window: Optional[MaintenanceWindow] = None
        partial_windows: list[MaintenanceWindow] = []

        for window in site_windows:
            if window.contains_incident(start_ep, end_ep):
                containing_window = window
                break
            if window.overlaps_interval(start_ep, end_ep):
                partial_windows.append(window)

        if containing_window is not None:
            classification = "planned"
            ticket = containing_window.ticket
            activity = containing_window.activity
            reason = (
                f"Fully contained within approved maintenance window "
                f"{containing_window.ticket} ({containing_window.activity}, "
                f"{format_utc_timestamp(containing_window.start_utc_epoch)} to "
                f"{format_utc_timestamp(containing_window.end_utc_epoch)} UTC)."
            )
        elif partial_windows:
            classification = "unplanned"
            ticket = partial_windows[0].ticket
            activity = partial_windows[0].activity
            reason = (
                f"Only partially overlaps maintenance window {partial_windows[0].ticket} "
                f"({format_utc_timestamp(partial_windows[0].start_utc_epoch)} to "
                f"{format_utc_timestamp(partial_windows[0].end_utc_epoch)} UTC); "
                f"classified as unplanned per rule R6."
            )
        else:
            classification = "unplanned"
            ticket = None
            activity = None
            reason = "No approved maintenance window covers this site during the outage interval."

        affected_cells = sorted({o.cell_id for o in group})
        incidents.append(
            MergedIncident(
                incident_id=f"INC-{idx:03d}",
                site_id=site_id,
                cluster=cluster,
                vendor=vendor,
                start_epoch=start_ep,
                end_epoch=end_ep,
                duration_minutes=(end_ep - start_ep) // 60,
                affected_cells=affected_cells,
                affected_cell_count=len(affected_cells),
                classification=classification,
                maintenance_ticket=ticket,
                maintenance_activity=activity,
                classification_reason=reason,
                cell_outages=group,
            )
        )

    return incidents
