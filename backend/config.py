"""Configuration and constants for SignalShift."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta, timezone
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
OUTPUT_DIR = BASE_DIR / "output"
DEFAULT_DB_PATH = OUTPUT_DIR / "signalshift.db"

CELLS_CSV = DATA_DIR / "cells.csv"
MAINTENANCE_CSV = DATA_DIR / "maintenance.csv"
KPI_CSV = DATA_DIR / "kpi_5min.csv"

HANDOVER_REF = "NOC-3160"

INTERVAL_SECONDS = 300
LATE_ARRIVAL_SECONDS = 7200  # 2 hours = 24 five-minute intervals
EXPECTED_INTERVALS_48H = 576
BYTES_PER_GB = 1_000_000_000

IST_TZ = timezone(timedelta(hours=5, minutes=30))
UTC_TZ = timezone.utc


@dataclass(frozen=True)
class SleepingCellConfig:
    """Configurable thresholds for sleeping-cell detection."""

    min_consecutive_intervals: int = 6
    min_historical_bytes: int = 100_000_000
    min_historical_positive_ratio: float = 0.80


@dataclass(frozen=True)
class PipelineConfig:
    """Pipeline execution configuration."""

    kpi_csv: Path = KPI_CSV
    cells_csv: Path = CELLS_CSV
    maintenance_csv: Path = MAINTENANCE_CSV
    db_path: Path = DEFAULT_DB_PATH
    workers: int = 4
    batch_size: int = 500
    queue_maxsize: int = 32
    min_down_intervals: int = 2
    sleeping: SleepingCellConfig = SleepingCellConfig()
