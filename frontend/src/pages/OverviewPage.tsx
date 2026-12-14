import React, { useState } from "react";
import {
  Activity,
  AlertOctagon,
  CalendarClock,
  Check,
  CheckCircle2,
  ClipboardCopy,
  Database,
  FileText,
  Gauge,
  Moon,
  Wrench,
} from "lucide-react";
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { MetricCard } from "../components/MetricCard";
import type {
  NavPage,
  SummaryResponse,
  TimezoneMode,
  TrafficPoint,
} from "../types/api";
import { formatBytes, formatNumber, formatTimestamp } from "../utils/format";

interface OverviewPageProps {
  summaryData: SummaryResponse;
  trafficSeries: TrafficPoint[];
  timezone: TimezoneMode;
  changeRequestApplied: boolean;
  onNavigate: (page: NavPage) => void;
}

export const OverviewPage: React.FC<OverviewPageProps> = ({
  summaryData,
  trafficSeries,
  timezone,
  changeRequestApplied,
  onNavigate,
}) => {
  const {
    summary,
    longest_unplanned_incidents,
    sleeping_summary,
    vendor_breakdown,
  } = summaryData;
  const [copied, setCopied] = useState(false);

  const obsStart = formatTimestamp(
    summary.observation_start_utc,
    summary.observation_start_ist,
    timezone
  );
  const obsEnd = formatTimestamp(
    summary.observation_end_utc,
    summary.observation_end_ist,
    timezone
  );
  const longestText = summary.longest_unplanned_incident
    ? `The longest unplanned incident affected site ${summary.longest_unplanned_incident.site_id} for ${summary.longest_unplanned_incident.duration_minutes} minutes (${summary.longest_unplanned_incident.incident_id}).`
    : "No unplanned incidents were detected.";
  const correctionNote = changeRequestApplied
    ? "Revised dataset active (late backfill applied with 3-interval incident threshold)."
    : "Baseline dataset active (late correction not yet applied).";

  const handoverText = `During ${obsStart} to ${obsEnd}, the network carried ${formatNumber(
    summary.total_traffic_gb
  )} GB of downlink traffic across ${summary.total_cells} cells (${summary.total_sites} sites). ${summary.unplanned_incidents} unplanned and ${summary.planned_incidents} planned site incidents were detected. ${longestText} ${summary.sleeping_cell_count} sleeping-cell suspects require investigation, and ${formatNumber(
    summary.unexpected_missing_readings
  )} active interval readings were missing (${summary.data_completeness_pct.toFixed(
    2
  )}% completeness). ${correctionNote}`;

  const handleCopySummary = async () => {
    try {
      if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(handoverText);
      } else {
        throw new Error("Clipboard API unavailable");
      }
    } catch {
      const textarea = document.createElement("textarea");
      textarea.value = handoverText;
      textarea.style.position = "fixed";
      textarea.style.opacity = "0";
      document.body.appendChild(textarea);
      textarea.select();
      document.execCommand("copy");
      document.body.removeChild(textarea);
    }
    setCopied(true);
    window.setTimeout(() => setCopied(false), 2000);
  };

  const chartData = trafficSeries.map((pt) => ({
    ...pt,
    label: formatTimestamp(pt.ts_utc, pt.ts_ist, timezone, true),
    fullTs: formatTimestamp(pt.ts_utc, pt.ts_ist, timezone, false),
  }));

  const incidentBreakdown = [
    {
      name: "Unplanned",
      count: summary.unplanned_incidents,
      fill: "#dc2626",
    },
    {
      name: "Planned",
      count: summary.planned_incidents,
      fill: "#2563eb",
    },
  ];

  return (
    <div className="space-y-6">
      {/* Top 6 Summary Cards */}
      <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-6 gap-4">
        <MetricCard
          title="Downlink Traffic"
          value={`${formatNumber(summary.total_traffic_gb)} GB`}
          subtitle={`${formatNumber(summary.total_traffic_bytes)} bytes`}
          icon={Activity}
          tone="default"
        />
        <MetricCard
          title="Unplanned Incidents"
          value={String(summary.unplanned_incidents)}
          subtitle={
            summary.longest_unplanned_incident
              ? `Longest: ${summary.longest_unplanned_incident.site_id} (${summary.longest_unplanned_incident.duration_minutes}m)`
              : "No unplanned outages"
          }
          icon={AlertOctagon}
          tone="danger"
        />
        <MetricCard
          title="Planned Incidents"
          value={String(summary.planned_incidents)}
          subtitle="Fully inside maintenance"
          icon={Wrench}
          tone="info"
        />
        <MetricCard
          title="Sleeping Suspects"
          value={String(summary.sleeping_cell_count)}
          subtitle="Healthy but silent cells"
          icon={Moon}
          tone="warning"
        />
        <MetricCard
          title="Mean PRB Util"
          value={`${summary.mean_prb_pct.toFixed(2)}%`}
          subtitle="Normalized across 3 vendors"
          icon={Gauge}
          tone="lavender"
        />
        <MetricCard
          title="Data Completeness"
          value={`${summary.data_completeness_pct.toFixed(2)}%`}
          subtitle={`${formatNumber(summary.unexpected_missing_readings)} missing active`}
          icon={CheckCircle2}
          tone="success"
        />
      </div>

      {/* Shift Handover Summary */}
      <section className="bg-[var(--brand-card)] rounded-xl border border-[var(--brand-border)] p-4 shadow-xs">
        <div className="flex flex-wrap items-center justify-between gap-2 mb-2">
          <div className="flex items-center gap-2">
            <div className="p-1.5 rounded-lg bg-[var(--brand-lavender)] text-[var(--brand-secondary-dark)]">
              <FileText className="h-4 w-4" />
            </div>
            <h3 className="text-sm font-semibold text-[var(--brand-text)]">
              Shift Handover Summary
            </h3>
            <span
              className={`text-[11px] font-semibold px-2 py-0.5 rounded-full ${
                changeRequestApplied
                  ? "bg-[var(--brand-blue-light)] text-[var(--brand-primary-dark)]"
                  : "bg-[var(--brand-lavender)] text-[var(--brand-secondary-dark)]"
              }`}
            >
              {changeRequestApplied ? "Revised Dataset" : "Baseline Dataset"}
            </span>
          </div>

          <button
            type="button"
            onClick={handleCopySummary}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold border border-[var(--brand-border)] bg-[var(--brand-blue-light)] text-[var(--brand-primary-dark)] hover:bg-[#DFE9FF] transition-colors"
          >
            {copied ? (
              <>
                <Check className="h-3.5 w-3.5 text-emerald-700" />
                <span>Copied</span>
              </>
            ) : (
              <>
                <ClipboardCopy className="h-3.5 w-3.5" />
                <span>Copy Summary</span>
              </>
            )}
          </button>
        </div>

        <p className="text-xs sm:text-sm text-[var(--brand-text)] leading-relaxed bg-[var(--brand-bg)] border border-[var(--brand-border)] rounded-lg px-3.5 py-2.5">
          {handoverText}
        </p>
      </section>

      {/* Main 48h Traffic Chart + Incident Breakdown */}
      <div className="grid grid-cols-1 xl:grid-cols-3 gap-6">
        <section className="xl:col-span-2 bg-[var(--brand-card)] rounded-xl border border-[var(--brand-border)] p-5 shadow-xs">
          <div className="flex flex-wrap items-center justify-between gap-2 mb-4">
            <div>
              <h3 className="text-sm font-semibold text-[var(--brand-text)]">
                48-Hour Network Downlink Traffic (5-Minute Intervals)
              </h3>
              <p className="text-xs text-[var(--brand-text-secondary)]">
                {formatTimestamp(
                  summary.observation_start_utc,
                  summary.observation_start_ist,
                  timezone
                )}{" "}
                to{" "}
                {formatTimestamp(
                  summary.observation_end_utc,
                  summary.observation_end_ist,
                  timezone
                )}
              </p>
            </div>
            <span className="text-xs font-medium px-2.5 py-1 rounded-full bg-[var(--brand-blue-light)] text-[var(--brand-primary-dark)]">
              {summary.total_slots} intervals ({timezone})
            </span>
          </div>

          <div className="h-72 w-full">
            <ResponsiveContainer width="100%" height="100%">
              <AreaChart data={chartData}>
                <defs>
                  <linearGradient id="trafficFill" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="5%" stopColor="#4F73D9" stopOpacity={0.22} />
                    <stop offset="95%" stopColor="#9275D9" stopOpacity={0.04} />
                  </linearGradient>
                </defs>
                <CartesianGrid strokeDasharray="3 3" stroke="#E5E7F0" />
                <XAxis
                  dataKey="label"
                  tick={{ fontSize: 11, fill: "#64748B" }}
                  minTickGap={40}
                />
                <YAxis
                  tick={{ fontSize: 11, fill: "#64748B" }}
                  tickFormatter={(v) => `${v} GB`}
                  width={60}
                />
                <Tooltip
                  content={({ active, payload }) => {
                    if (!active || !payload?.length) return null;
                    const p = payload[0].payload as TrafficPoint & {
                      fullTs: string;
                    };
                    return (
                      <div className="bg-[var(--brand-sidebar)] text-white text-xs rounded-lg p-3 shadow-lg border border-[#2B3359] space-y-1">
                        <div className="font-semibold text-white">
                          {p.fullTs}
                        </div>
                        <div>Traffic: {p.gb.toFixed(2)} GB</div>
                        <div>
                          Mean PRB:{" "}
                          {p.mean_prb !== null ? `${p.mean_prb.toFixed(2)}%` : "—"}
                        </div>
                        <div>
                          Active cells: {p.active_cells} · Down: {p.down_cells}
                        </div>
                      </div>
                    );
                  }}
                />
                <Area
                  type="monotone"
                  dataKey="gb"
                  stroke="#4F73D9"
                  strokeWidth={2}
                  fill="url(#trafficFill)"
                />
              </AreaChart>
            </ResponsiveContainer>
          </div>
        </section>

        {/* Incident Breakdown & Network Health Summary */}
        <section className="bg-[var(--brand-card)] rounded-xl border border-[var(--brand-border)] p-5 shadow-xs flex flex-col justify-between gap-4">
          <div>
            <h3 className="text-sm font-semibold text-[var(--brand-text)]">
              Incident Classification Breakdown
            </h3>
            <p className="text-xs text-[var(--brand-text-secondary)] mt-0.5">
              {summary.total_incidents} merged site-level incidents
            </p>
            <div className="h-44 w-full mt-3">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={incidentBreakdown} layout="vertical" margin={{ left: 12, right: 20 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#E5E7F0" horizontal={false} />
                  <XAxis type="number" tick={{ fontSize: 11, fill: "#64748B" }} allowDecimals={false} />
                  <YAxis type="category" dataKey="name" tick={{ fontSize: 12, fill: "#172033" }} width={80} />
                  <Tooltip
                    formatter={(value) => [`${value} incidents`, "Count"]}
                  />
                  <Bar dataKey="count" radius={[0, 6, 6, 0]} barSize={28}>
                    {incidentBreakdown.map((entry) => (
                      <Cell key={entry.name} fill={entry.fill} />
                    ))}
                  </Bar>
                </BarChart>
              </ResponsiveContainer>
            </div>
          </div>

          <div className="border-t border-[var(--brand-border)] pt-4 space-y-2 text-xs">
            <div className="flex items-center gap-2 font-semibold text-[var(--brand-text)]">
              <Database className="h-4 w-4 text-[var(--brand-primary-dark)]" />
              <span>Network Inventory & Completeness</span>
            </div>
            <div className="grid grid-cols-2 gap-y-1.5 text-[var(--brand-text-secondary)]">
              <span>Active / Total Cells</span>
              <span className="text-right font-medium text-[var(--brand-text)]">
                {summary.total_cells - summary.decommissioned_cells} / {summary.total_cells}
              </span>
              <span>Total Sites</span>
              <span className="text-right font-medium text-[var(--brand-text)]">
                {summary.total_sites}
              </span>
              <span>Decommissioned Cells</span>
              <span className="text-right font-medium text-[var(--brand-text)]">
                {summary.decommissioned_cells} ({formatNumber(summary.expected_retired_intervals)} retired slots)
              </span>
              <span>Expected Active Readings</span>
              <span className="text-right font-medium text-[var(--brand-text)]">
                {formatNumber(summary.expected_active_readings)}
              </span>
              <span>Actual Active Readings</span>
              <span className="text-right font-medium text-[var(--brand-text)]">
                {formatNumber(summary.actual_active_readings)}
              </span>
            </div>
            <div className="pt-2 border-t border-[var(--brand-border)] flex flex-wrap gap-2">
              {vendor_breakdown.map((vb) => (
                <span
                  key={vb.vendor}
                  className="px-2 py-1 rounded bg-[var(--brand-lavender)] text-[var(--brand-secondary-dark)] font-medium"
                >
                  {vb.vendor}: {vb.cell_count} cells · {formatNumber(vb.total_gb)} GB
                </span>
              ))}
            </div>
          </div>
        </section>
      </div>

      {/* Bottom Tables: Longest Unplanned Incidents & Sleeping-Cell Summary */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <section className="bg-[var(--brand-card)] rounded-xl border border-[var(--brand-border)] p-5 shadow-xs">
          <div className="flex items-center justify-between mb-3">
            <div className="flex items-center gap-2">
              <CalendarClock className="h-4 w-4 text-red-600" />
              <h3 className="text-sm font-semibold text-[var(--brand-text)]">
                Longest Unplanned Incidents
              </h3>
            </div>
            <button
              type="button"
              onClick={() => onNavigate("incidents")}
              className="text-xs font-medium text-[var(--brand-primary-dark)] hover:underline"
            >
              View all incidents
            </button>
          </div>
          <div className="overflow-x-auto" role="region" aria-label="Longest unplanned incidents" tabIndex={0}>
            <table className="w-full text-xs text-left border-collapse">
              <thead>
                <tr className="border-b border-[var(--brand-border)] text-[var(--brand-text-secondary)]">
                  <th className="py-2 pr-3 font-semibold">Incident</th>
                  <th className="py-2 pr-3 font-semibold">Site</th>
                  <th className="py-2 pr-3 font-semibold">Vendor</th>
                  <th className="py-2 pr-3 font-semibold">Start ({timezone})</th>
                  <th className="py-2 pr-3 font-semibold text-right">Duration</th>
                  <th className="py-2 font-semibold text-right">Cells</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {longest_unplanned_incidents.map((inc) => (
                  <tr key={inc.incident_id} className="hover:bg-slate-50">
                    <td className="py-2 pr-3 font-mono font-medium text-slate-900">
                      {inc.incident_id}
                    </td>
                    <td className="py-2 pr-3 font-medium text-slate-800">
                      {inc.site_id}
                    </td>
                    <td className="py-2 pr-3 text-slate-600">{inc.vendor}</td>
                    <td className="py-2 pr-3 text-slate-600 whitespace-nowrap">
                      {formatTimestamp(inc.start_utc, inc.start_ist, timezone, true)}
                    </td>
                    <td className="py-2 pr-3 text-right font-semibold text-red-700">
                      {inc.duration_minutes} min
                    </td>
                    <td className="py-2 text-right text-slate-700">
                      {inc.affected_cell_count}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>

        <section className="bg-[var(--brand-card)] rounded-xl border border-[var(--brand-border)] p-5 shadow-xs">
          <div className="flex items-center justify-between mb-3">
            <div className="flex items-center gap-2">
              <Moon className="h-4 w-4 text-amber-600" />
              <h3 className="text-sm font-semibold text-[var(--brand-text)]">
                Sleeping-Cell Suspects Summary
              </h3>
            </div>
            <button
              type="button"
              onClick={() => onNavigate("sleeping")}
              className="text-xs font-medium text-[var(--brand-primary-dark)] hover:underline"
            >
              Inspect evidence
            </button>
          </div>
          <div className="overflow-x-auto" role="region" aria-label="Sleeping-cell suspects summary" tabIndex={0}>
            <table className="w-full text-xs text-left border-collapse">
              <thead>
                <tr className="border-b border-[var(--brand-border)] text-[var(--brand-text-secondary)]">
                  <th className="py-2 pr-3 font-semibold">Cell ID</th>
                  <th className="py-2 pr-3 font-semibold">Vendor</th>
                  <th className="py-2 pr-3 font-semibold">Window ({timezone})</th>
                  <th className="py-2 pr-3 font-semibold text-right">Silent</th>
                  <th className="py-2 pr-3 font-semibold text-right">Yesterday</th>
                  <th className="py-2 font-semibold text-right">Drop</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {sleeping_summary.map((sc) => (
                  <tr key={sc.cell_id} className="hover:bg-slate-50">
                    <td className="py-2 pr-3 font-mono font-semibold text-slate-900">
                      {sc.cell_id}
                    </td>
                    <td className="py-2 pr-3 text-slate-600">{sc.vendor}</td>
                    <td className="py-2 pr-3 text-slate-600 whitespace-nowrap">
                      {formatTimestamp(sc.start_utc, sc.start_ist, timezone, true)}
                    </td>
                    <td className="py-2 pr-3 text-right font-medium text-amber-700">
                      {sc.silent_duration_minutes} min
                    </td>
                    <td className="py-2 pr-3 text-right text-slate-700">
                      {formatBytes(sc.previous_day_bytes)}
                    </td>
                    <td className="py-2 text-right font-semibold text-red-700">
                      -{sc.traffic_reduction_pct.toFixed(1)}%
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      </div>
    </div>
  );
};
