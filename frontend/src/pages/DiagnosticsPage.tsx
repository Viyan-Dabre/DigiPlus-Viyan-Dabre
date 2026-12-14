import React, { useEffect, useState } from "react";
import { AlertTriangle, CheckCircle2, Cpu, SlidersHorizontal } from "lucide-react";
import { api } from "../services/api";
import type {
  AnswersResponse,
  ChangeRequestResponse,
  PipelineStatsResponse,
  TimezoneMode,
} from "../types/api";
import { formatNumber } from "../utils/format";

interface DiagnosticsPageProps {
  timezone: TimezoneMode;
}

export const DiagnosticsPage: React.FC<DiagnosticsPageProps> = ({
  timezone,
}) => {
  const [stats, setStats] = useState<PipelineStatsResponse | null>(null);
  const [answers, setAnswers] = useState<AnswersResponse["answers"] | null>(null);
  const [changeReq, setChangeReq] = useState<ChangeRequestResponse["change_request"] | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    setLoading(true);
    Promise.all([api.getPipelineStats(), api.getAnswers(), api.getChangeRequest()])
      .then(([sRes, aRes, crRes]) => {
        if (!active) return;
        setStats(sRes);
        setAnswers(aRes.answers);
        setChangeReq(crRes.change_request);
        setError(null);
      })
      .catch((err) => {
        if (!active) return;
        setError(
          err instanceof Error ? err.message : "Failed to load diagnostics"
        );
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, []);

  if (loading) {
    return (
      <div className="bg-white rounded-xl border border-slate-200 p-8 text-center text-sm text-slate-500">
        Loading pipeline diagnostics...
      </div>
    );
  }

  if (error || !stats || !answers) {
    return (
      <div className="bg-red-50 border border-red-200 text-red-800 px-4 py-3 rounded-lg text-sm">
        {error ?? "Diagnostics unavailable"}
      </div>
    );
  }

  const { measurements, configuration, vendor_normalization, data_dictionary_discrepancy } =
    stats.pipeline_stats;

  const measurementRows: Array<[string, string]> = [
    ["Raw rows processed", formatNumber(measurements.raw_rows_processed)],
    ["Clean readings (after deduplication)", formatNumber(measurements.clean_readings)],
    ["Duplicate rows removed", formatNumber(measurements.duplicates_removed)],
    ["Unexpected missing readings", formatNumber(measurements.unexpected_missing_readings)],
    ["Expected retired intervals", formatNumber(measurements.expected_retired_intervals)],
    ["Expected active readings", formatNumber(measurements.expected_active_readings)],
    ["Counter resets detected", formatNumber(measurements.counter_resets)],
    ["Empty PRB readings (post-dedup)", formatNumber(measurements.empty_prb_readings)],
    ["Down cell intervals (avail_sec = 0)", formatNumber(measurements.down_cell_intervals)],
    ["Isolated down intervals", formatNumber(measurements.isolated_down_intervals)],
    ["Qualifying cell outage periods", formatNumber(measurements.qualifying_cell_outage_periods)],
    ["Merged site incidents", formatNumber(measurements.merged_site_incidents)],
    ["Processing duration", `${measurements.processing_duration_seconds.toFixed(4)} s`],
    ["Throughput", `${formatNumber(measurements.rows_per_second)} rows/s`],
  ];

  const configRows: Array<[string, string]> = [
    ["Configured worker processes", String(configuration.workers)],
    ["Streaming batch size", formatNumber(configuration.batch_size)],
    ["Bounded queue max size", String(configuration.queue_maxsize)],
    ["Late-arrival window", `${configuration.late_arrival_window_seconds} s (2h / 24 intervals)`],
    ["Sleeping min consecutive intervals", `${configuration.sleeping_min_consecutive_intervals} (30 min)`],
    ["Sleeping min historical bytes", `${formatNumber(configuration.sleeping_min_historical_bytes)} bytes`],
    ["Sleeping min historical active ratio", `${(configuration.sleeping_min_historical_positive_ratio * 100).toFixed(0)}%`],
  ];

  return (
    <div className="space-y-6">
      {/* Measurements vs Configuration */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <section className="bg-[var(--brand-card)] rounded-xl border border-[var(--brand-border)] p-5 shadow-xs">
          <div className="flex items-center gap-2 mb-3">
            <Cpu className="h-4 w-4 text-[var(--brand-primary-dark)]" />
            <h3 className="text-sm font-semibold text-[var(--brand-text)]">
              Actual Pipeline Measurements
            </h3>
            <span className="ml-auto text-[11px] font-semibold px-2 py-0.5 rounded bg-[var(--brand-blue-light)] text-[var(--brand-primary-dark)]">
              Measured from CSV
            </span>
          </div>
          <dl className="divide-y divide-slate-100 text-xs">
            {measurementRows.map(([k, v]) => (
              <div key={k} className="py-2 flex justify-between gap-4">
                <dt className="text-slate-600">{k}</dt>
                <dd className="font-mono font-semibold text-slate-900">{v}</dd>
              </div>
            ))}
          </dl>
        </section>

        <div className="space-y-6">
          <section className="bg-[var(--brand-card)] rounded-xl border border-[var(--brand-border)] p-5 shadow-xs">
            <div className="flex items-center gap-2 mb-3">
              <SlidersHorizontal className="h-4 w-4 text-[var(--brand-secondary-dark)]" />
              <h3 className="text-sm font-semibold text-[var(--brand-text)]">
                Pipeline Configuration Parameters
              </h3>
              <span className="ml-auto text-[11px] font-semibold px-2 py-0.5 rounded bg-[var(--brand-lavender)] text-[var(--brand-secondary-dark)]">
                Static Config
              </span>
            </div>
            <dl className="divide-y divide-slate-100 text-xs">
              {configRows.map(([k, v]) => (
                <div key={k} className="py-2 flex justify-between gap-4">
                  <dt className="text-slate-600">{k}</dt>
                  <dd className="font-mono font-semibold text-slate-900">{v}</dd>
                </div>
              ))}
            </dl>
          </section>

          {/* Challenge Answers A1-A7 */}
          <section className="bg-[var(--brand-card)] rounded-xl border border-[var(--brand-border)] p-5 shadow-xs">
            <div className="flex items-center gap-2 mb-3">
              <CheckCircle2 className="h-4 w-4 text-emerald-600" />
              <h3 className="text-sm font-semibold text-slate-900">
                Computed Challenge Answers (A1–A7)
              </h3>
            </div>
            <dl className="divide-y divide-slate-100 text-xs">
              <div className="py-2 flex justify-between gap-4">
                <dt className="text-slate-600">A1: Clean readings after deduplication</dt>
                <dd className="font-mono font-semibold text-slate-900">{formatNumber(answers.A1)}</dd>
              </div>
              <div className="py-2 flex justify-between gap-4">
                <dt className="text-slate-600">A2: Total downlink traffic (GB)</dt>
                <dd className="font-mono font-semibold text-slate-900">{answers.A2.toFixed(2)}</dd>
              </div>
              <div className="py-2 flex justify-between gap-4">
                <dt className="text-slate-600">A3: Unplanned site incidents</dt>
                <dd className="font-mono font-semibold text-slate-900">{answers.A3}</dd>
              </div>
              <div className="py-2 flex justify-between gap-4">
                <dt className="text-slate-600">A4: Mean normalized PRB (%)</dt>
                <dd className="font-mono font-semibold text-slate-900">{answers.A4.toFixed(2)}%</dd>
              </div>
              <div className="py-2 flex justify-between gap-4">
                <dt className="text-slate-600">A5: Sorted sleeping-cell IDs</dt>
                <dd className="font-mono font-semibold text-slate-900 text-right">{answers.A5}</dd>
              </div>
              <div className="py-2 flex justify-between gap-4">
                <dt className="text-slate-600">A6: Revised total traffic (GB)</dt>
                <dd className="font-mono font-semibold text-[var(--brand-primary-dark)]">
                  {answers.A6 !== null ? answers.A6.toFixed(2) : "Pending"}
                </dd>
              </div>
              <div className="py-2 flex justify-between gap-4">
                <dt className="text-slate-600">A7: Revised unplanned incidents</dt>
                <dd className="font-mono font-semibold text-[var(--brand-primary-dark)]">
                  {answers.A7 !== null ? answers.A7 : "Pending"}
                </dd>
              </div>
            </dl>
          </section>
        </div>
      </div>

      {/* Change Request Comparison Section */}
      {changeReq && (
        <section className="bg-[var(--brand-card)] rounded-xl border border-[var(--brand-border)] p-5 shadow-xs space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h3 className="text-sm font-semibold text-[var(--brand-text)]">
                Change Request Comparison (Original vs Revised Dataset)
              </h3>
              <p className="text-xs text-[var(--brand-text-secondary)] mt-0.5">
                {changeReq.applied
                  ? `Applied ${changeReq.late_file ?? "kpi_late.csv"} incrementally without re-reading kpi_5min.csv (${changeReq.processing_duration_seconds}s).`
                  : "Change request has not been applied yet; dashboard is showing baseline dataset."}
              </p>
            </div>
            <span
              className={`text-xs font-semibold px-2.5 py-1 rounded-full ${
                changeReq.applied
                  ? "bg-[var(--brand-blue-light)] text-[var(--brand-primary-dark)]"
                  : "bg-[var(--brand-lavender)] text-[var(--brand-secondary-dark)]"
              }`}
            >
              {changeReq.applied ? "Revised Dataset Active" : "Baseline Dataset Active"}
            </span>
          </div>

          {changeReq.applied && changeReq.original && changeReq.revised && changeReq.differences && changeReq.late_row_stats && (
            <>
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 bg-[var(--brand-bg)] rounded-lg p-3 border border-[var(--brand-border)] text-xs">
                <div>
                  <div className="text-[var(--brand-text-secondary)]">Late Rows Processed</div>
                  <div className="font-bold text-[var(--brand-text)] mt-0.5">
                    {formatNumber(changeReq.late_row_stats.late_rows_received)} (
                    {changeReq.late_row_stats.new_readings_inserted} new,{" "}
                    {changeReq.late_row_stats.existing_readings_replaced} replaced)
                  </div>
                </div>
                <div>
                  <div className="text-[var(--brand-text-secondary)]">Stale / Ignored</div>
                  <div className="font-bold text-[var(--brand-text)] mt-0.5">
                    {formatNumber(changeReq.late_row_stats.stale_or_duplicate_ignored)}
                  </div>
                </div>
                <div>
                  <div className="text-[var(--brand-text-secondary)]">Affected Cells</div>
                  <div className="font-bold text-[var(--brand-text)] mt-0.5">
                    {changeReq.late_row_stats.affected_cells_count}
                  </div>
                </div>
                <div>
                  <div className="text-[var(--brand-text-secondary)]">Affected Sites</div>
                  <div className="font-bold text-[var(--brand-text)] mt-0.5">
                    {changeReq.late_row_stats.affected_sites_count}
                  </div>
                </div>
              </div>

              <div className="overflow-x-auto" role="region" aria-label="Change request comparison" tabIndex={0}>
                <table className="w-full text-xs text-left border-collapse">
                  <thead>
                    <tr className="border-b border-[var(--brand-border)] text-[var(--brand-text-secondary)]">
                      <th className="py-2 pr-3 font-semibold">Metric</th>
                      <th className="py-2 pr-3 font-semibold text-right">Original Dataset</th>
                      <th className="py-2 pr-3 font-semibold text-right">Revised Dataset</th>
                      <th className="py-2 font-semibold text-right">Difference</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    <tr>
                      <td className="py-2 pr-3 text-[var(--brand-text)]">Downlink Traffic (GB)</td>
                      <td className="py-2 pr-3 text-right font-mono">{changeReq.original.total_traffic_gb.toFixed(2)} GB</td>
                      <td className="py-2 pr-3 text-right font-mono font-semibold text-[var(--brand-primary-dark)]">{changeReq.revised.total_traffic_gb.toFixed(2)} GB</td>
                      <td className="py-2 text-right font-mono">+{changeReq.differences.traffic_gb_delta.toFixed(4)} GB ({formatNumber(changeReq.differences.traffic_bytes_delta)} B)</td>
                    </tr>
                    <tr>
                      <td className="py-2 pr-3 text-[var(--brand-text)]">Clean Readings</td>
                      <td className="py-2 pr-3 text-right font-mono">{formatNumber(changeReq.original.clean_readings)}</td>
                      <td className="py-2 pr-3 text-right font-mono font-semibold text-[var(--brand-primary-dark)]">{formatNumber(changeReq.revised.clean_readings)}</td>
                      <td className="py-2 text-right font-mono">{changeReq.differences.clean_readings_delta >= 0 ? "+" : ""}{formatNumber(changeReq.differences.clean_readings_delta)}</td>
                    </tr>
                    <tr>
                      <td className="py-2 pr-3 text-[var(--brand-text)]">Missing Readings</td>
                      <td className="py-2 pr-3 text-right font-mono">{formatNumber(changeReq.original.missing_readings)}</td>
                      <td className="py-2 pr-3 text-right font-mono font-semibold text-[var(--brand-primary-dark)]">{formatNumber(changeReq.revised.missing_readings)}</td>
                      <td className="py-2 text-right font-mono">{changeReq.differences.missing_readings_delta}</td>
                    </tr>
                    <tr>
                      <td className="py-2 pr-3 text-[var(--brand-text)]">Planned Incidents</td>
                      <td className="py-2 pr-3 text-right font-mono">{changeReq.original.planned_incidents}</td>
                      <td className="py-2 pr-3 text-right font-mono font-semibold text-blue-700">{changeReq.revised.planned_incidents}</td>
                      <td className="py-2 text-right font-mono">{changeReq.differences.planned_incidents_delta}</td>
                    </tr>
                    <tr>
                      <td className="py-2 pr-3 text-[var(--brand-text)]">Unplanned Incidents</td>
                      <td className="py-2 pr-3 text-right font-mono">{changeReq.original.unplanned_incidents}</td>
                      <td className="py-2 pr-3 text-right font-mono font-semibold text-red-700">{changeReq.revised.unplanned_incidents}</td>
                      <td className="py-2 text-right font-mono">{changeReq.differences.unplanned_incidents_delta}</td>
                    </tr>
                    <tr>
                      <td className="py-2 pr-3 text-[var(--brand-text)]">Minimum Down Intervals</td>
                      <td className="py-2 pr-3 text-right font-mono">{changeReq.min_down_intervals_before}</td>
                      <td className="py-2 pr-3 text-right font-mono font-semibold text-[var(--brand-primary-dark)]">{changeReq.min_down_intervals_after}</td>
                      <td className="py-2 text-right font-mono">+{(changeReq.min_down_intervals_after ?? 2) - changeReq.min_down_intervals_before}</td>
                    </tr>
                  </tbody>
                </table>
              </div>
            </>
          )}
        </section>
      )}

      {/* Data Dictionary Discrepancy + Vendor PRB Verification */}
      <section className="bg-[var(--brand-card)] rounded-xl border border-[var(--brand-border)] p-5 shadow-xs space-y-4">
        <div className="flex items-start gap-3 bg-amber-50 border border-amber-200 rounded-lg p-4">
          <AlertTriangle className="h-5 w-5 text-amber-600 shrink-0 mt-0.5" />
          <div className="text-xs space-y-1.5">
            <h3 className="font-semibold text-amber-900 text-sm">
              Data Dictionary PRB Unit Discrepancy Verified
            </h3>
            <p className="text-amber-900">
              <strong>Dictionary Claim:</strong>{" "}
              {data_dictionary_discrepancy.dictionary_claim}
            </p>
            <p className="text-amber-900">
              <strong>Dataset Observation:</strong>{" "}
              {data_dictionary_discrepancy.actual_observation}
            </p>
          </div>
        </div>

        <div className="overflow-x-auto" role="region" aria-label="Vendor PRB normalization verification" tabIndex={0}>
          <table className="w-full text-xs text-left border-collapse">
            <thead>
              <tr className="border-b border-slate-200 text-slate-500">
                <th className="py-2 pr-3 font-semibold">Vendor</th>
                <th className="py-2 pr-3 font-semibold">Applied Rule</th>
                <th className="py-2 pr-3 font-semibold text-right">Valid Readings</th>
                <th className="py-2 pr-3 font-semibold text-right">Empty PRB</th>
                <th className="py-2 pr-3 font-semibold text-right">Raw Min / Max</th>
                <th className="py-2 pr-3 font-semibold text-right">Normalized Min / Max</th>
                <th className="py-2 font-semibold text-right">Mean PRB</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {Object.entries(vendor_normalization).map(([vname, v]) => (
                <tr key={vname} className="hover:bg-slate-50">
                  <td className="py-2.5 pr-3 font-semibold text-slate-900">{vname}</td>
                  <td className="py-2.5 pr-3 text-slate-600">
                    {data_dictionary_discrepancy.applied_normalization[vname]}
                  </td>
                  <td className="py-2.5 pr-3 text-right font-mono">
                    {formatNumber(v.valid_readings)}
                  </td>
                  <td className="py-2.5 pr-3 text-right font-mono">
                    {formatNumber(v.empty_readings)}
                  </td>
                  <td className="py-2.5 pr-3 text-right font-mono">
                    {v.raw_min} / {v.raw_max}
                  </td>
                  <td className="py-2.5 pr-3 text-right font-mono font-semibold text-[var(--brand-primary-dark)]">
                    {v.normalized_min} / {v.normalized_max}
                  </td>
                  <td className="py-2.5 text-right font-mono font-semibold">
                    {v.mean_normalized_prb !== null ? `${v.mean_normalized_prb.toFixed(2)}%` : "—"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      {/* Maintenance Windows Reference */}
      <section className="bg-[var(--brand-card)] rounded-xl border border-[var(--brand-border)] p-5 shadow-xs">
        <h3 className="text-sm font-semibold text-slate-900 mb-3">
          Approved Maintenance Windows ({stats.maintenance_windows.length} tickets, showing{" "}
          {timezone})
        </h3>
        <div className="overflow-x-auto" role="region" aria-label="Approved maintenance windows" tabIndex={0}>
          <table className="w-full text-xs text-left border-collapse">
            <thead>
              <tr className="border-b border-slate-200 text-slate-500">
                <th className="py-2 pr-3 font-semibold">Ticket</th>
                <th className="py-2 pr-3 font-semibold">Site</th>
                <th className="py-2 pr-3 font-semibold">Activity</th>
                <th className="py-2 pr-3 font-semibold">Start ({timezone})</th>
                <th className="py-2 font-semibold">End ({timezone})</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {stats.maintenance_windows.map((mw) => (
                <tr key={mw.ticket} className="hover:bg-slate-50">
                  <td className="py-2 pr-3 font-mono font-semibold text-slate-900">
                    {mw.ticket}
                  </td>
                  <td className="py-2 pr-3 font-medium text-slate-800">{mw.site_id}</td>
                  <td className="py-2 pr-3 text-slate-600">{mw.activity}</td>
                  <td className="py-2 pr-3 font-mono text-slate-700">
                    {timezone === "UTC" ? mw.start_utc : mw.start_ist}
                  </td>
                  <td className="py-2 font-mono text-slate-700">
                    {timezone === "UTC" ? mw.end_utc : mw.end_ist}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
};
