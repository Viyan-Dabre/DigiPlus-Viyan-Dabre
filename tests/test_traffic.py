"""Unit tests for cumulative traffic calculation and PRB normalization."""

from __future__ import annotations

import pytest

from backend.normalization import VendorPrbStats, normalize_prb
from backend.traffic import CellTrafficState, bytes_to_gb


def test_first_counter_reading_produces_zero_volume() -> None:
    state = CellTrafficState()
    vol, has_prev, is_reset = state.process(5_000_000)
    assert vol == 0
    assert has_prev is False
    assert is_reset is False
    assert state.total_bytes == 0
    assert state.counter_resets == 0


def test_normal_cumulative_increments_and_gb_rounding() -> None:
    state = CellTrafficState()
    state.process(1_000_000_000)
    vol1, has_prev1, reset1 = state.process(1_750_000_000)
    vol2, has_prev2, reset2 = state.process(2_256_000_000)
    assert (vol1, has_prev1, reset1) == (750_000_000, True, False)
    assert (vol2, has_prev2, reset2) == (506_000_000, True, False)
    assert state.total_bytes == 1_256_000_000
    assert bytes_to_gb(state.total_bytes) == 1.26


def test_counter_restart_uses_current_counter_and_counts_reset() -> None:
    state = CellTrafficState()
    state.process(50_000)
    vol1, _, reset1 = state.process(90_000)
    vol2, has_prev2, reset2 = state.process(12_345)
    assert (vol1, reset1) == (40_000, False)
    assert (vol2, has_prev2, reset2) == (12_345, True, True)
    assert state.counter_resets == 1
    assert state.total_bytes == 52_345


def test_missing_reading_preserves_previous_valid_counter() -> None:
    # Missing 00:05 reading between 00:00 (counter=100) and 00:10 (counter=350)
    # must compute 350 - 100 = 250 without treating missing as 0.
    state = CellTrafficState()
    state.process(100)
    vol, has_prev, is_reset = state.process(350)
    assert (vol, has_prev, is_reset) == (250, True, False)
    assert state.counter_resets == 0
    assert state.total_bytes == 250


def test_prb_null_exclusion_zero_inclusion_and_charlie_normalization() -> None:
    assert normalize_prb("", "ALPHA") is None
    assert normalize_prb("   ", "CHARLIE") is None
    assert normalize_prb(None, "BRAVO") is None

    assert normalize_prb("0", "ALPHA") == 0.0
    assert normalize_prb("0.0", "CHARLIE") == 0.0
    assert normalize_prb("45.25", "ALPHA") == pytest.approx(45.25)
    assert normalize_prb("45.25", "BRAVO") == pytest.approx(45.25)
    assert normalize_prb("0.4525", "CHARLIE") == pytest.approx(45.25)

    stats = VendorPrbStats("CHARLIE")
    stats.update_empty()
    v0 = normalize_prb("0.0", "CHARLIE")
    v1 = normalize_prb("0.5", "CHARLIE")
    assert v0 is not None and v1 is not None
    stats.update_valid(0.0, v0)
    stats.update_valid(0.5, v1)
    assert stats.empty_count == 1
    assert stats.valid_count == 2
    assert round(stats.norm_sum / stats.valid_count, 2) == 25.0
