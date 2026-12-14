import React, { useEffect, useState } from "react";
import { AlertCircle, Download, Grid3x3, Moon } from "lucide-react";
import {
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ReferenceArea,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { api } from "../services/api";
import type { HeatmapFocus, SleepingCellSuspect, TimezoneMode } from "../types/api";
import { downloadCsv } from "../utils/csv";
import { formatBytes, formatTimestamp } from "../utils/format";

interface SleepingCellsPageProps {
  timezone: TimezoneMode;
  gridStartEpoch: number;
  totalSlots: number;
  onViewOnHeatmap: (focus: HeatmapFocus) => void;
}

export const SleepingCellsPage: React.FC<SleepingCellsPageProps> = ({
  timezone,
  gridStartEpoch,
  totalSlots,
  onViewOnHeatmap,
}) => {
  const [suspects, setSuspects] = useState<SleepingCellSuspect[]>([]);
  const [selectedId, setSelectedId] = useState<string>("");
  const [selectedRunIdx, setSelectedRunIdx] = useState<number | "all">("all");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    setLoading(true);
    api
      .getSleepingCells()
      .then((res) => {
        if (!active) return;
        setSuspects(res.suspects);
        if (res.suspects.length > 0) {
          setSelectedId((prev) => prev || res.suspects[0].cell_id);
        }
        setError(null);
      })
      .catch((err) => {
        if (!active) return;
        setError(
          err instanceof Error ? err.message : "Failed to load sleeping cells"
        );
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, []);

  const selected = suspects.find((s) => s.cell_id === selectedId) ?? suspects[0];

  const activeSlots =
    selected == null
      ? []
      : selectedRunIdx === "all"
      ? selected.timeline_slots
      : selected.runs[selectedRunIdx]?.slot_comparisons ?? [];

  const chartData = activeSlots.map((slot) => ({
    label: formatTimestamp(slot.ts_utc, slot.ts_ist, timezone, true),
    fullTs: formatTimestamp(slot.ts_utc, slot.ts_ist, timezone),
    yesterdayMb:
      slot.yesterday_bytes !== null
        ? Number((slot.yesterday_bytes / 1_000_000).toFixed(2))
        : null,
    todayMb:
      slot.today_bytes !== null
        ? Number((slot.today_bytes / 1_000_000).toFixed(2))
        : null,
    inRun: Boolean(slot.in_qualifying_run),
    missingToday: Boolean(slot.missing_today),
  }));

  if (loading) {
    return (
      <div className="bg-white rounded-xl border border-slate-200 p-8 text-center text-sm text-slate-500">
        Loading sleeping-cell evidence...
      </div>
    );
  }

  if (error) {
    return (
      <div className="bg-red-50 border border-red-200 text-red-800 px-4 py-3 rounded-lg text-sm">
        {error}
      </div>
    );
  }

  return (
    <div className="grid grid-cols-1 xl:grid-cols-3 gap-6">
      {/* Suspects List */}
      <div className="space-y-3">
        <div className="bg-[var(--brand-card)] rounded-xl border border-[var(--brand-border)] p-4 shadow-xs">
          <div className="flex items-center justify-between gap-2 text-sm font-semibold text-[var(--brand-text)]">
            <div className="flex items-center gap-2">
              <Moon className="h-4 w-4 text-amber-600" />
              <span>Detected Sleeping Cells ({suspects.length})</span>
            </div>
            <button
              type="button"
              disabled={suspects.length === 0}
              onClick={() => {
                const dateStr = new Date().toISOString().slice(0, 10);
                downloadCsv(
                  `signalshift-sleeping-cells-${dateStr}.csv`,
                  [
                    "Cell ID",
                    "Site ID",
                    "Vendor",
                    "Cluster",
                    "Start Timestamp",
                    "End Timestamp",
                    "Timezone",
                    "Silent Duration (min)",
                    "Yesterday Bytes",
                    "Today Bytes",
                    "Traffic Reduction (%)",
                    "Availability (%)",
                    "Connected Users",
                    "Historical Busy Slots",
                  ],
                  suspects.map((sc) => [
                    sc.cell_id,
                    sc.site_id,
                    sc.vendor,
                    sc.cluster,
                    timezone === "UTC" ? sc.start_utc : sc.start_ist,
                    timezone === "UTC" ? sc.end_utc : sc.end_ist,
                    timezone,
                    sc.silent_duration_minutes,
                    sc.previous_day_bytes,
                    sc.current_day_bytes,
                    sc.traffic_reduction_pct,
                    sc.availability_pct,
                    sc.connected_users,
                    `${sc.historical_busy_slots}/${sc.matched_slots_count}`,
                  ])
                );
              }}
              className="inline-flex items-center gap-1 px-2.5 py-1 rounded-md text-xs font-semibold border border-[var(--brand-border)] bg-[var(--brand-blue-light)] text-[var(--brand-primary-dark)] hover:bg-[#DFE9FF] disabled:opacity-50"
            >
              <Download className="h-3.5 w-3.5" />
              <span>Export CSV</span>
            </button>
          </div>
          <p className="text-xs text-[var(--brand-text-secondary)] mt-1">
            Cells reporting 100% availability (300s) with zero connected users and
            zero downlink traffic across 6+ consecutive Day-2 slots where Day-1
            matched slots carried ≥100 MB with ≥80% active intervals.
          </p>
        </div>

        <div className="space-y-2.5">
          {suspects.map((sc) => {
            const isActive = selected?.cell_id === sc.cell_id;
            return (
              <button
                key={sc.cell_id}
                type="button"
                onClick={() => {
                  setSelectedId(sc.cell_id);
                  setSelectedRunIdx("all");
                }}
                className={`w-full text-left bg-[var(--brand-card)] rounded-xl border p-4 transition-all shadow-xs ${
                  isActive
                    ? "border-[var(--brand-primary)] ring-2 ring-[var(--brand-blue-light)]"
                    : "border-[var(--brand-border)] hover:border-[#C8D1EB]"
                }`}
              >
                <div className="flex items-center justify-between">
                  <div>
                    <span className="font-mono font-bold text-sm text-slate-900">
                      {sc.cell_id}
                    </span>
                    <span className="ml-2 text-xs text-slate-500">
                      {sc.site_id} · {sc.vendor} · {sc.cluster}
                    </span>
                  </div>
                  <span className="px-2 py-0.5 rounded-full text-xs font-semibold bg-amber-100 text-amber-800">
                    {sc.silent_duration_minutes} min
                  </span>
                </div>

                <div className="grid grid-cols-3 gap-2 mt-3 text-xs">
                  <div>
                    <div className="text-slate-400">Yesterday</div>
                    <div className="font-semibold text-slate-800">
                      {formatBytes(sc.previous_day_bytes)}
                    </div>
                  </div>
                  <div>
                    <div className="text-slate-400">Today</div>
                    <div className="font-semibold text-red-700">
                      {formatBytes(sc.current_day_bytes)}
                    </div>
                  </div>
                  <div>
                    <div className="text-slate-400">Reduction</div>
                    <div className="font-semibold text-red-700">
                      -{sc.traffic_reduction_pct.toFixed(1)}%
                    </div>
                  </div>
                </div>
              </button>
            );
          })}
        </div>
      </div>

      {/* Selected Suspect Evidence & Comparison Chart */}
      {selected && (
        <div className="xl:col-span-2 space-y-5">
          <div className="bg-[var(--brand-card)] rounded-xl border border-[var(--brand-border)] p-5 shadow-xs space-y-4">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div>
                <h3 className="text-base font-bold text-slate-900 font-mono">
                  {selected.cell_id}{" "}
                  <span className="font-sans font-normal text-sm text-slate-500">
                    ({selected.site_id} · {selected.vendor} · {selected.cluster})
                  </span>
                </h3>
                <p className="text-xs text-slate-500 mt-0.5">
                  {formatTimestamp(selected.start_utc, selected.start_ist, timezone)} →{" "}
                  {formatTimestamp(selected.end_utc, selected.end_ist, timezone)}
                </p>
              </div>
              <div className="flex flex-wrap items-center gap-2 text-xs">
                <span className="px-2.5 py-1 rounded-md bg-emerald-50 text-emerald-800 font-semibold">
                  Avail: {selected.availability_pct.toFixed(0)}%
                </span>
                <span className="px-2.5 py-1 rounded-md bg-amber-50 text-amber-800 font-semibold">
                  RRC Users: {selected.connected_users}
                </span>
                <span className="px-2.5 py-1 rounded-md bg-slate-100 text-slate-800 font-semibold">
                  Busy Baseline: {selected.historical_busy_slots}/
                  {selected.matched_slots_count} slots
                </span>
                <button
                  type="button"
                  onClick={() => {
                    const hlStart = Math.max(
                      0,
                      Math.floor((selected.start_epoch - gridStartEpoch) / 300)
                    );
                    const hlEnd = Math.min(
                      totalSlots,
                      Math.ceil((selected.end_epoch - gridStartEpoch) / 300)
                    );
                    onViewOnHeatmap({
                      cell: selected.cell_id,
                      site: selected.site_id,
                      startSlot: Math.max(0, hlStart - 6),
                      endSlot: Math.min(totalSlots, hlEnd + 6),
                      highlightStartSlot: hlStart,
                      highlightEndSlot: hlEnd,
                      label: `${selected.cell_id} (Sleeping)`,
                    });
                  }}
                  className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-md text-xs font-semibold bg-[var(--brand-primary-dark)] text-white hover:opacity-95 transition-opacity"
                >
                  <Grid3x3 className="h-3.5 w-3.5" />
                  <span>View on Heatmap</span>
                </button>
              </div>
            </div>

            <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 bg-slate-50 rounded-lg p-3 border border-slate-100 text-xs">
              <div>
                <div className="text-slate-500">Silent Duration</div>
                <div className="font-bold text-slate-900 text-sm mt-0.5">
                  {selected.silent_duration_minutes} min ({selected.qualifying_intervals} slots)
                </div>
              </div>
              <div>
                <div className="text-slate-500">Yesterday Matched</div>
                <div className="font-bold text-slate-900 text-sm mt-0.5">
                  {formatBytes(selected.previous_day_bytes)}
                </div>
              </div>
              <div>
                <div className="text-slate-500">Today Matched</div>
                <div className="font-bold text-red-700 text-sm mt-0.5">
                  {formatBytes(selected.current_day_bytes)} (-{selected.traffic_reduction_pct.toFixed(1)}%)
                </div>
              </div>
              <div>
                <div className="text-slate-500">Mean PRB (Hist / Today)</div>
                <div className="font-bold text-slate-900 text-sm mt-0.5">
                  {selected.historical_mean_prb ?? "—"}% /{" "}
                  {selected.current_mean_prb ?? "—"}%
                </div>
              </div>
            </div>

            <div className="flex items-start gap-2.5 text-xs text-slate-700 bg-amber-50/60 border border-amber-200 rounded-lg p-3 leading-relaxed">
              <AlertCircle className="h-4 w-4 text-amber-600 shrink-0 mt-0.5" />
              <p>{selected.explanation}</p>
            </div>
          </div>

          {/* Yesterday vs Today Evidence Chart */}
          <div className="bg-[var(--brand-card)] rounded-xl border border-[var(--brand-border)] p-5 shadow-xs space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <h4 className="text-sm font-semibold text-[var(--brand-text)]">
                  Day-1 Baseline vs Day-2 Traffic (MB per 5-min Slot)
                </h4>
                <p className="text-xs text-[var(--brand-text-secondary)]">
                  Missing intervals appear as explicit line breaks (gaps).
                </p>
              </div>

              <div className="flex flex-wrap gap-1.5">
                <button
                  type="button"
                  onClick={() => setSelectedRunIdx("all")}
                  className={`px-2.5 py-1 rounded-md text-xs font-semibold border ${
                    selectedRunIdx === "all"
                      ? "bg-[var(--brand-primary-dark)] text-white border-[var(--brand-primary-dark)]"
                      : "bg-white text-[var(--brand-text)] border-[var(--brand-border)] hover:bg-[var(--brand-blue-light)]"
                  }`}
                >
                  Full Window ({selected.runs.length} run{selected.runs.length > 1 ? "s" : ""})
                </button>
                {selected.runs.map((run, idx) => (
                  <button
                    key={run.start_utc}
                    type="button"
                    onClick={() => setSelectedRunIdx(idx)}
                    className={`px-2.5 py-1 rounded-md text-xs font-semibold border ${
                      selectedRunIdx === idx
                        ? "bg-[var(--brand-primary-dark)] text-white border-[var(--brand-primary-dark)]"
                        : "bg-white text-[var(--brand-text)] border-[var(--brand-border)] hover:bg-[var(--brand-blue-light)]"
                    }`}
                  >
                    Run #{idx + 1} ({run.duration_minutes}m)
                  </button>
                ))}
              </div>
            </div>

            <div className="h-72 w-full">
              <ResponsiveContainer width="100%" height="100%">
                <LineChart data={chartData}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#E5E7F0" />
                  <XAxis
                    dataKey="label"
                    tick={{ fontSize: 11, fill: "#64748B" }}
                    minTickGap={24}
                  />
                  <YAxis
                    tick={{ fontSize: 11, fill: "#64748B" }}
                    tickFormatter={(v) => `${v} MB`}
                    width={64}
                  />
                  <Tooltip
                    content={({ active, payload }) => {
                      if (!active || !payload?.length) return null;
                      const pt = payload[0].payload;
                      return (
                        <div className="bg-[var(--brand-sidebar)] text-white text-xs rounded-lg p-3 shadow-lg border border-[#2B3359] space-y-1">
                          <div className="font-semibold">{pt.fullTs}</div>
                          <div className="text-[#C4B5FD]">
                            Yesterday:{" "}
                            {pt.yesterdayMb !== null ? `${pt.yesterdayMb} MB` : "Missing"}
                          </div>
                          <div className="text-amber-300">
                            Today:{" "}
                            {pt.todayMb !== null ? `${pt.todayMb} MB` : "Missing interval"}
                          </div>
                        </div>
                      );
                    }}
                  />
                  <Legend wrapperStyle={{ fontSize: "12px" }} />
                  {chartData.map((pt, idx) =>
                    pt.inRun ? (
                      <ReferenceArea
                        key={pt.label + idx}
                        x1={pt.label}
                        x2={pt.label}
                        fill="#fef3c7"
                        fillOpacity={0.5}
                      />
                    ) : null
                  )}
                  <Line
                    type="monotone"
                    dataKey="yesterdayMb"
                    name="Yesterday (Day 1 Baseline)"
                    stroke="#9275D9"
                    strokeWidth={2}
                    dot={{ r: 2 }}
                    connectNulls={false}
                  />
                  <Line
                    type="monotone"
                    dataKey="todayMb"
                    name="Today (Day 2 Observed)"
                    stroke="#d97706"
                    strokeWidth={2.5}
                    dot={{ r: 2.5 }}
                    connectNulls={false}
                  />
                </LineChart>
              </ResponsiveContainer>
            </div>

            {/* Individual Qualifying Runs Table */}
            <div>
              <h5 className="text-xs font-semibold uppercase tracking-wider text-slate-500 mb-2">
                Qualifying Silent Runs ({selected.runs.length})
              </h5>
              <div className="overflow-x-auto" role="region" aria-label="Qualifying runs" tabIndex={0}>
                <table className="w-full text-xs text-left border-collapse">
                  <thead>
                    <tr className="border-b border-slate-200 text-slate-500">
                      <th className="py-2 pr-3 font-semibold">Run</th>
                      <th className="py-2 pr-3 font-semibold">Start ({timezone})</th>
                      <th className="py-2 pr-3 font-semibold">End ({timezone})</th>
                      <th className="py-2 pr-3 font-semibold text-right">Duration</th>
                      <th className="py-2 pr-3 font-semibold text-right">Yesterday</th>
                      <th className="py-2 pr-3 font-semibold text-right">Today</th>
                      <th className="py-2 font-semibold text-right">Busy Slots</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {selected.runs.map((run, idx) => (
                      <tr key={run.start_utc} className="hover:bg-slate-50">
                        <td className="py-2 pr-3 font-mono font-semibold text-slate-900">
                          #{idx + 1}
                        </td>
                        <td className="py-2 pr-3 whitespace-nowrap text-slate-700">
                          {formatTimestamp(run.start_utc, run.start_ist, timezone)}
                        </td>
                        <td className="py-2 pr-3 whitespace-nowrap text-slate-700">
                          {formatTimestamp(run.end_utc, run.end_ist, timezone)}
                        </td>
                        <td className="py-2 pr-3 text-right font-medium text-amber-700">
                          {run.duration_minutes}m ({run.intervals})
                        </td>
                        <td className="py-2 pr-3 text-right text-slate-800">
                          {formatBytes(run.previous_day_bytes)}
                        </td>
                        <td className="py-2 pr-3 text-right text-red-700 font-medium">
                          {formatBytes(run.current_day_bytes)}
                        </td>
                        <td className="py-2 text-right text-slate-700">
                          {run.historical_busy_slots}/{run.matched_slots}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
