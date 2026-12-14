"""Unit tests for down-cell run detection, incident merging, and IST maintenance rules."""

from __future__ import annotations

from backend.incidents import (
    CellOutageDetector,
    CellOutagePeriod,
    MaintenanceWindow,
    format_utc_timestamp,
    merge_site_incidents,
    parse_ist_to_utc_epoch,
    parse_utc_timestamp,
)


def _ep(ts: str) -> int:
    return parse_utc_timestamp(ts)


def test_single_down_interval_is_isolated_not_incident() -> None:
    det = CellOutageDetector("S1-1", "S1", "CL-01", "ALPHA")
    det.process(_ep("2026-12-07T01:00:00Z"), 300)
    det.process(_ep("2026-12-07T01:05:00Z"), 0)
    det.process(_ep("2026-12-07T01:10:00Z"), 300)
    det.finalize()

    assert det.down_intervals_total == 1
    assert len(det.isolated_down_epochs) == 1
    assert det.qualifying_outages == []


def test_two_consecutive_down_intervals_form_qualifying_outage() -> None:
    det = CellOutageDetector("S1-1", "S1", "CL-01", "ALPHA")
    det.process(_ep("2026-12-07T01:00:00Z"), 0)
    det.process(_ep("2026-12-07T01:05:00Z"), 0)
    det.process(_ep("2026-12-07T01:10:00Z"), 300)
    det.finalize()

    assert len(det.qualifying_outages) == 1
    out = det.qualifying_outages[0]
    assert out.start_epoch == _ep("2026-12-07T01:00:00Z")
    assert out.end_epoch == _ep("2026-12-07T01:10:00Z")
    assert out.down_intervals == 2


def test_missing_interval_interrupts_down_run() -> None:
    det = CellOutageDetector("S1-1", "S1", "CL-01", "ALPHA")
    # Down at 01:00, missing at 01:05, down at 01:10 -> 2 isolated, 0 qualifying
    det.process(_ep("2026-12-07T01:00:00Z"), 0)
    det.process(_ep("2026-12-07T01:10:00Z"), 0)
    det.finalize()

    assert det.down_intervals_total == 2
    assert len(det.isolated_down_epochs) == 2
    assert det.qualifying_outages == []

    # Down, down, missing, down, down -> 2 separate qualifying outages
    det2 = CellOutageDetector("S1-2", "S1", "CL-01", "ALPHA")
    det2.process(_ep("2026-12-07T02:00:00Z"), 0)
    det2.process(_ep("2026-12-07T02:05:00Z"), 0)
    det2.process(_ep("2026-12-07T02:15:00Z"), 0)
    det2.process(_ep("2026-12-07T02:20:00Z"), 0)
    det2.finalize()

    assert len(det2.qualifying_outages) == 2


def test_same_site_overlapping_and_transitive_merge() -> None:
    outages = [
        CellOutagePeriod("S1-1", "S1", "CL-01", "ALPHA", _ep("2026-12-07T01:00:00Z"), _ep("2026-12-07T01:20:00Z"), 4),
        CellOutagePeriod("S1-2", "S1", "CL-01", "ALPHA", _ep("2026-12-07T01:15:00Z"), _ep("2026-12-07T01:35:00Z"), 4),
        CellOutagePeriod("S1-3", "S1", "CL-01", "ALPHA", _ep("2026-12-07T01:30:00Z"), _ep("2026-12-07T01:45:00Z"), 3),
    ]
    incidents = merge_site_incidents(outages, {})
    assert len(incidents) == 1
    inc = incidents[0]
    assert inc.start_epoch == _ep("2026-12-07T01:00:00Z")
    assert inc.end_epoch == _ep("2026-12-07T01:45:00Z")
    assert inc.duration_minutes == 45
    assert inc.affected_cells == ["S1-1", "S1-2", "S1-3"]


def test_different_site_and_adjacent_non_overlapping_do_not_merge() -> None:
    outages = [
        CellOutagePeriod("S1-1", "S1", "CL-01", "ALPHA", _ep("2026-12-07T01:00:00Z"), _ep("2026-12-07T01:15:00Z"), 3),
        # Touching endpoint at 01:15:00Z on same site -> must NOT merge
        CellOutagePeriod("S1-2", "S1", "CL-01", "ALPHA", _ep("2026-12-07T01:15:00Z"), _ep("2026-12-07T01:30:00Z"), 3),
        # Overlapping time on DIFFERENT site -> must NOT merge
        CellOutagePeriod("S2-1", "S2", "CL-02", "BRAVO", _ep("2026-12-07T01:00:00Z"), _ep("2026-12-07T01:20:00Z"), 4),
    ]
    incidents = merge_site_incidents(outages, {})
    assert len(incidents) == 3


def test_ist_to_utc_across_midnight_and_maintenance_containment() -> None:
    # 2026-12-08 01:00 IST == 2026-12-07 19:30 UTC (crosses midnight backward!)
    # 2026-12-08 03:00 IST == 2026-12-07 21:30 UTC
    start_utc = parse_ist_to_utc_epoch("2026-12-08 01:00")
    end_utc = parse_ist_to_utc_epoch("2026-12-08 03:00")
    assert format_utc_timestamp(start_utc) == "2026-12-07T19:30:00Z"
    assert format_utc_timestamp(end_utc) == "2026-12-07T21:30:00Z"

    maint = {
        "S1": [
            MaintenanceWindow(
                ticket="CHG-100",
                site_id="S1",
                activity="Fibre re-route",
                start_utc_epoch=start_utc,
                end_utc_epoch=end_utc,
                start_ist="2026-12-08 01:00",
                end_ist="2026-12-08 03:00",
            )
        ],
        "S2": [
            MaintenanceWindow(
                ticket="CHG-101",
                site_id="S2",
                activity="Fibre re-route",
                start_utc_epoch=start_utc,
                end_utc_epoch=end_utc,
                start_ist="2026-12-08 01:00",
                end_ist="2026-12-08 03:00",
            )
        ],
    }
    outages = [
        # Exact boundary match on S1 -> planned
        CellOutagePeriod("S1-1", "S1", "CL-01", "ALPHA", _ep("2026-12-07T19:30:00Z"), _ep("2026-12-07T21:30:00Z"), 24),
        # Partial overlap on S2 (ends 21:40 > 21:30) -> unplanned
        CellOutagePeriod("S2-1", "S2", "CL-01", "ALPHA", _ep("2026-12-07T21:15:00Z"), _ep("2026-12-07T21:40:00Z"), 5),
    ]
    incidents = merge_site_incidents(outages, maint)
    assert len(incidents) == 2
    assert incidents[0].classification == "planned"
    assert incidents[0].maintenance_ticket == "CHG-100"
    assert incidents[1].classification == "unplanned"
    assert "partially overlaps" in incidents[1].classification_reason.lower()


def test_incident_crossing_utc_midnight() -> None:
    det = CellOutageDetector("S3-1", "S3", "CL-02", "BRAVO")
    det.process(_ep("2026-12-07T23:55:00Z"), 0)
    det.process(_ep("2026-12-08T00:00:00Z"), 0)
    det.process(_ep("2026-12-08T00:05:00Z"), 0)
    det.finalize()

    incidents = merge_site_incidents(det.qualifying_outages, {})
    assert len(incidents) == 1
    assert format_utc_timestamp(incidents[0].start_epoch) == "2026-12-07T23:55:00Z"
    assert format_utc_timestamp(incidents[0].end_epoch) == "2026-12-08T00:10:00Z"
    assert incidents[0].duration_minutes == 15
