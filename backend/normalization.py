"""Vendor-specific KPI normalization and discrepancy metadata."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

VENDOR_PRB_FACTORS: dict[str, float] = {
    "ALPHA": 1.0,
    "BRAVO": 1.0,
    "CHARLIE": 100.0,
}

DATA_DICTIONARY_DISCREPANCY = {
    "dictionary_claim": (
        "ALPHA and CHARLIE send PRB percentages (0-100); "
        "BRAVO sends a ratio between 0 and 1."
    ),
    "actual_observation": (
        "Exploratory verification on kpi_5min.csv shows ALPHA max=99.50, "
        "BRAVO max=99.50, and CHARLIE max=0.9950."
    ),
    "applied_normalization": {
        "ALPHA": "Retain raw value (factor x1.0)",
        "BRAVO": "Retain raw value (factor x1.0)",
        "CHARLIE": "Multiply raw value by 100 (factor x100.0)",
    },
}


@dataclass
class VendorPrbStats:
    """Tracks raw and normalized PRB bounds per vendor for verification."""

    vendor: str
    valid_count: int = 0
    empty_count: int = 0
    raw_min: Optional[float] = None
    raw_max: Optional[float] = None
    norm_min: Optional[float] = None
    norm_max: Optional[float] = None
    norm_sum: float = 0.0

    def update_empty(self) -> None:
        self.empty_count += 1

    def update_valid(self, raw_val: float, norm_val: float) -> None:
        self.valid_count += 1
        self.norm_sum += norm_val
        if self.raw_min is None or raw_val < self.raw_min:
            self.raw_min = raw_val
        if self.raw_max is None or raw_val > self.raw_max:
            self.raw_max = raw_val
        if self.norm_min is None or norm_val < self.norm_min:
            self.norm_min = norm_val
        if self.norm_max is None or norm_val > self.norm_max:
            self.norm_max = norm_val

    def merge(self, other: VendorPrbStats) -> None:
        self.valid_count += other.valid_count
        self.empty_count += other.empty_count
        self.norm_sum += other.norm_sum
        if other.raw_min is not None and (
            self.raw_min is None or other.raw_min < self.raw_min
        ):
            self.raw_min = other.raw_min
        if other.raw_max is not None and (
            self.raw_max is None or other.raw_max > self.raw_max
        ):
            self.raw_max = other.raw_max
        if other.norm_min is not None and (
            self.norm_min is None or other.norm_min < self.norm_min
        ):
            self.norm_min = other.norm_min
        if other.norm_max is not None and (
            self.norm_max is None or other.norm_max > self.norm_max
        ):
            self.norm_max = other.norm_max


def normalize_prb(raw_value: str | float | None, vendor: str) -> Optional[float]:
    """Parse and normalize a raw PRB reading into a 0-100 percentage.

    Returns None for empty/missing PRB values so callers exclude them from
    both numerator and denominator while preserving valid 0.0 readings.
    """
    if raw_value is None:
        return None
    if isinstance(raw_value, str):
        stripped = raw_value.strip()
        if stripped == "":
            return None
        numeric = float(stripped)
    else:
        numeric = float(raw_value)

    factor = VENDOR_PRB_FACTORS.get(vendor.upper())
    if factor is None:
        raise ValueError(f"Unknown vendor for PRB normalization: {vendor!r}")
    return numeric * factor
