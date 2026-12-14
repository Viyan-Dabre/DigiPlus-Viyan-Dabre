"""Traffic volume calculation from cumulative downlink byte counters."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from backend.config import BYTES_PER_GB


@dataclass
class CellTrafficState:
    """Maintains chronological cumulative counter state for a single cell."""

    prev_counter: Optional[int] = None
    total_bytes: int = 0
    counter_resets: int = 0

    def process(self, current_counter: int) -> tuple[int, bool, bool]:
        """Compute interval traffic bytes from cumulative counter.

        Returns (volume_bytes, has_prev_counter, is_reset).
        """
        if self.prev_counter is None:
            self.prev_counter = current_counter
            return 0, False, False

        if current_counter >= self.prev_counter:
            volume = current_counter - self.prev_counter
            is_reset = False
        else:
            volume = current_counter
            self.counter_resets += 1
            is_reset = True

        self.prev_counter = current_counter
        self.total_bytes += volume
        return volume, True, is_reset


def bytes_to_gb(total_bytes: int) -> float:
    """Convert integer bytes to GB (1 GB = 1,000,000,000 bytes), rounded to 2 decimals."""
    return round(total_bytes / BYTES_PER_GB, 2)
