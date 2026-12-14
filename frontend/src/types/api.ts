export type TimezoneMode = "UTC" | "IST";

export type NavPage =
  | "overview"
  | "incidents"
  | "heatmap"
  | "sleeping"
  | "diagnostics";

export interface HeatmapFocus {
  site?: string;
  cell?: string;
  startSlot: number;
  endSlot: number;
  highlightStartSlot?: number;
  highlightEndSlot?: number;
  label?: string;
}

export interface ApiEnvelope<T> {
  handover_ref: string;
  data: T;
  meta?: Record<string, unknown>;
}

export interface NetworkSummary {
  total_cells: number;
  total_sites: number;
  decommissioned_cells: number;
  observation_start_utc: string;
  observation_end_utc: string;
  observation_start_ist: string;
  observation_end_ist: string;
  total_slots: number;
  total_traffic_bytes: number;
  total_traffic_gb: number;
  mean_prb_pct: number;
  data_completeness_pct: number;
  planned_incidents: number;
  unplanned_incidents: number;
  total_incidents: number;
  longest_unplanned_incident: {
    incident_id: string;
    site_id: string;
    duration_minutes: number;
  } | null;
  sleeping_cell_count: number;
  sleeping_cell_ids: string[];
  theoretical_grid_positions: number;
  expected_retired_intervals: number;
  expected_active_readings: number;
  actual_active_readings: number;
  unexpected_missing_readings: number;
}

export interface IncidentEvidence {
  cell_id: string;
  start_utc: string;
  end_utc: string;
  start_ist: string;
  end_ist: string;
  down_intervals: number;
  duration_minutes: number;
}

export interface Incident {
  incident_id: string;
  site_id: string;
  cluster: string;
  vendor: string;
  start_epoch: number;
  end_epoch: number;
  start_utc: string;
  end_utc: string;
  start_ist: string;
  end_ist: string;
  duration_minutes: number;
  affected_cells: string[];
  affected_cell_count: number;
  classification: "planned" | "unplanned";
  maintenance_ticket: string | null;
  maintenance_activity: string | null;
  classification_reason: string;
  evidence: IncidentEvidence[];
}

export interface TrafficPoint {
  slot_idx: number;
  ts_epoch: number;
  ts_utc: string;
  ts_ist: string;
  bytes: number;
  gb: number;
  mean_prb: number | null;
  active_cells: number;
  down_cells: number;
}

export interface HeatmapLegendItem {
  code: string;
  label: string;
  color: string;
}

export interface HeatmapCellRow {
  cell_id: string;
  site_id: string;
  cluster: string;
  vendor: string;
  band_mhz: number;
  status: string;
  completeness_pct: number;
  is_sleeping_suspect: boolean;
  heatmap_row: string;
}

export interface HeatmapResponse {
  grid: {
    total_slots: number;
    interval_seconds: number;
    slot_timestamps_utc: string[];
    slot_timestamps_ist: string[];
  };
  legend: HeatmapLegendItem[];
  cell_count: number;
  cells: HeatmapCellRow[];
}

export interface SleepingSlotComparison {
  slot_idx: number;
  ts_utc: string;
  ts_ist: string;
  ts_epoch: number;
  today_bytes: number | null;
  yesterday_bytes: number | null;
  today_prb: number | null;
  yesterday_prb: number | null;
  avail_sec?: number;
  rrc_conn?: number;
  in_qualifying_run?: boolean;
  missing_today?: boolean;
  missing_yesterday?: boolean;
}

export interface SleepingRun {
  start_utc: string;
  end_utc: string;
  start_ist: string;
  end_ist: string;
  intervals: number;
  duration_minutes: number;
  previous_day_bytes: number;
  current_day_bytes: number;
  historical_busy_slots: number;
  matched_slots: number;
  current_mean_prb: number | null;
  historical_mean_prb: number | null;
  slot_comparisons: SleepingSlotComparison[];
}

export interface SleepingCellSuspect {
  cell_id: string;
  site_id: string;
  vendor: string;
  cluster: string;
  start_epoch: number;
  end_epoch: number;
  start_utc: string;
  end_utc: string;
  start_ist: string;
  end_ist: string;
  silent_duration_minutes: number;
  qualifying_intervals: number;
  previous_day_bytes: number;
  current_day_bytes: number;
  traffic_reduction_pct: number;
  availability_pct: number;
  connected_users: number;
  historical_busy_slots: number;
  matched_slots_count: number;
  current_mean_prb: number | null;
  historical_mean_prb: number | null;
  runs: SleepingRun[];
  timeline_slots: SleepingSlotComparison[];
  explanation: string;
}

export interface SummaryResponse {
  summary: NetworkSummary;
  longest_unplanned_incidents: Incident[];
  sleeping_summary: Array<{
    cell_id: string;
    site_id: string;
    vendor: string;
    cluster: string;
    start_utc: string;
    end_utc: string;
    start_ist: string;
    end_ist: string;
    silent_duration_minutes: number;
    previous_day_bytes: number;
    current_day_bytes: number;
    traffic_reduction_pct: number;
  }>;
  vendor_breakdown: Array<{
    vendor: string;
    cell_count: number;
    total_gb: number;
    avg_completeness_pct: number;
  }>;
  filters: {
    vendors: string[];
    clusters: string[];
  };
}

export interface AnswersResponse {
  answers: {
    A1: number;
    A2: number;
    A3: number;
    A4: number;
    A5: string;
    A6: number | null;
    A7: number | null;
    change_request_status: string;
  };
}

export interface PipelineStatsResponse {
  pipeline_stats: {
    measurements: {
      raw_rows_processed: number;
      clean_readings: number;
      duplicates_removed: number;
      unexpected_missing_readings: number;
      expected_retired_intervals: number;
      expected_active_readings: number;
      counter_resets: number;
      empty_prb_readings: number;
      down_cell_intervals: number;
      isolated_down_intervals: number;
      qualifying_cell_outage_periods: number;
      merged_site_incidents: number;
      processing_duration_seconds: number;
      rows_per_second: number;
    };
    configuration: {
      workers: number;
      batch_size: number;
      queue_maxsize: number;
      late_arrival_window_seconds: number;
      sleeping_min_consecutive_intervals: number;
      sleeping_min_historical_bytes: number;
      sleeping_min_historical_positive_ratio: number;
    };
    vendor_normalization: Record<
      string,
      {
        factor: number;
        valid_readings: number;
        empty_readings: number;
        raw_min: number | null;
        raw_max: number | null;
        normalized_min: number | null;
        normalized_max: number | null;
        mean_normalized_prb: number | null;
      }
    >;
    data_dictionary_discrepancy: {
      dictionary_claim: string;
      actual_observation: string;
      applied_normalization: Record<string, string>;
    };
  };
  maintenance_windows: Array<{
    ticket: string;
    site_id: string;
    activity: string;
    start_ist: string;
    end_ist: string;
    start_utc: string;
    end_utc: string;
  }>;
}

export interface CellDetailResponse {
  cell: {
    cell_id: string;
    site_id: string;
    cluster: string;
    vendor: string;
    band_mhz: number;
    status: string;
    decommissioned_at_utc: string | null;
    expected_retired: number;
    expected_active: number;
    actual_unique: number;
    actual_active_readings: number;
    missing_readings: number;
    completeness_pct: number;
    total_bytes: number;
    total_gb: number;
    counter_resets: number;
    mean_prb: number | null;
    empty_prb_count: number;
    down_intervals: number;
    isolated_down_intervals: number;
    is_sleeping_suspect: boolean;
    heatmap_row: string;
  };
  incidents: Incident[];
  sleeping_detail: SleepingCellSuspect | null;
}

export interface ChangeRequestSnapshot {
  clean_readings: number;
  missing_readings: number;
  total_traffic_bytes: number;
  total_traffic_gb: number;
  mean_prb_pct: number;
  planned_incidents: number;
  unplanned_incidents: number;
  merged_incidents: number;
  qualifying_cell_outages: number;
}

export interface ChangeRequestResponse {
  change_request: {
    applied: boolean;
    applied_at_utc?: string;
    late_file?: string;
    reread_original_kpi_csv?: boolean;
    processing_duration_seconds?: number;
    min_down_intervals_before: number;
    min_down_intervals_after: number | null;
    late_row_stats?: {
      late_rows_received: number;
      new_readings_inserted: number;
      existing_readings_replaced: number;
      stale_or_duplicate_ignored: number;
      affected_cells_count: number;
      affected_sites_count: number;
      affected_cells: string[];
      affected_sites: string[];
    };
    original?: ChangeRequestSnapshot;
    revised?: ChangeRequestSnapshot;
    differences?: {
      clean_readings_delta: number;
      missing_readings_delta: number;
      traffic_bytes_delta: number;
      traffic_gb_delta: number;
      planned_incidents_delta: number;
      unplanned_incidents_delta: number;
      merged_incidents_delta: number;
    };
  };
}
