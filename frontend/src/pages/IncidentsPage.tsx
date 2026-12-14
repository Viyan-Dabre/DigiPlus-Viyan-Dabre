import React, { useEffect, useState } from "react";
import { ArrowDown, ArrowUp, Download, Grid3x3, Search, X } from "lucide-react";
import { api } from "../services/api";
import type { HeatmapFocus, Incident, TimezoneMode } from "../types/api";
import { downloadCsv } from "../utils/csv";
import { formatTimestamp } from "../utils/format";

interface IncidentsPageProps {
  timezone: TimezoneMode;
  vendors: string[];
  clusters: string[];
  gridStartEpoch: number;
  totalSlots: number;
  onViewOnHeatmap: (focus: HeatmapFocus) => void;
}

export const IncidentsPage: React.FC<IncidentsPageProps> = ({
  timezone,
  vendors,
  clusters,
  gridStartEpoch,
  totalSlots,
  onViewOnHeatmap,
}) => {
  const [incidents, setIncidents] = useState<Incident[]>([]);
  const [totals, setTotals] = useState({ all: 0, planned: 0, unplanned: 0 });
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [classification, setClassification] = useState<"all" | "unplanned" | "planned">("all");
  const [vendor, setVendor] = useState("ALL");
  const [cluster, setCluster] = useState("ALL");
  const [search, setSearch] = useState("");
  const [sortBy, setSortBy] = useState<"start_epoch" | "duration_minutes">("start_epoch");
  const [order, setOrder] = useState<"asc" | "desc">("asc");
  const [selected, setSelected] = useState<Incident | null>(null);

  useEffect(() => {
    let active = true;
    setLoading(true);
    api
      .getIncidents({
        classification,
        vendor,
        cluster,
        search: search.trim(),
        sort_by: sortBy,
        order,
      })
      .then((res) => {
        if (!active) return;
        setIncidents(res.incidents);
        setTotals(res.totals);
        setError(null);
      })
      .catch((err) => {
        if (!active) return;
        setError(err instanceof Error ? err.message : "Failed to load incidents");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [classification, vendor, cluster, search, sortBy, order]);

  const toggleSort = (col: "start_epoch" | "duration_minutes") => {
    if (sortBy === col) {
      setOrder((prev) => (prev === "asc" ? "desc" : "asc"));
    } else {
      setSortBy(col);
      setOrder(col === "duration_minutes" ? "desc" : "asc");
    }
  };

  return (
    <div className="space-y-4">
      {/* Filter Controls */}
      <div className="bg-[var(--brand-card)] rounded-xl border border-[var(--brand-border)] p-4 shadow-xs flex flex-wrap items-center gap-3">
        <div className="relative flex-1 min-w-[220px]">
          <Search className="h-4 w-4 text-[var(--brand-text-secondary)] absolute left-3 top-1/2 -translate-y-1/2" />
          <input
            type="text"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Search by site ID, cell ID, incident, or ticket..."
            className="w-full pl-9 pr-3 py-2 text-sm border border-[var(--brand-border)] rounded-lg focus:outline-none focus:ring-2 focus:ring-[var(--brand-primary)]"
          />
        </div>

        <div className="inline-flex rounded-lg border border-[var(--brand-border)] bg-[var(--brand-blue-light)] p-0.5">
          {(
            [
              { id: "all", label: `All (${totals.all})` },
              { id: "unplanned", label: `Unplanned (${totals.unplanned})` },
              { id: "planned", label: `Planned (${totals.planned})` },
            ] as const
          ).map((item) => (
            <button
              key={item.id}
              type="button"
              onClick={() => setClassification(item.id)}
              className={`px-3 py-1.5 text-xs font-semibold rounded-md transition-colors ${
                classification === item.id
                  ? "bg-white text-[var(--brand-primary-dark)] shadow-xs"
                  : "text-[var(--brand-text-secondary)] hover:text-[var(--brand-text)]"
              }`}
            >
              {item.label}
            </button>
          ))}
        </div>

        <select
          aria-label="Filter by vendor"
          value={vendor}
          onChange={(e) => setVendor(e.target.value)}
          className="px-3 py-2 text-xs font-medium border border-[var(--brand-border)] rounded-lg bg-white text-[var(--brand-text)] focus:outline-none focus:ring-2 focus:ring-[var(--brand-primary)]"
        >
          <option value="ALL">All Vendors</option>
          {vendors.map((v) => (
            <option key={v} value={v}>
              {v}
            </option>
          ))}
        </select>

        <select
          aria-label="Filter by cluster"
          value={cluster}
          onChange={(e) => setCluster(e.target.value)}
          className="px-3 py-2 text-xs font-medium border border-[var(--brand-border)] rounded-lg bg-white text-[var(--brand-text)] focus:outline-none focus:ring-2 focus:ring-[var(--brand-primary)]"
        >
          <option value="ALL">All Clusters</option>
          {clusters.map((c) => (
            <option key={c} value={c}>
              {c}
            </option>
          ))}
        </select>

        <button
          type="button"
          disabled={incidents.length === 0}
          onClick={() => {
            const dateStr = new Date().toISOString().slice(0, 10);
            downloadCsv(
              `signalshift-incidents-${dateStr}.csv`,
              [
                "Incident ID",
                "Site ID",
                "Vendor",
                "Cluster",
                "Classification",
                "Start Timestamp",
                "End Timestamp",
                "Timezone",
                "Duration (min)",
                "Affected Cells",
                "Maintenance Ticket",
              ],
              incidents.map((inc) => [
                inc.incident_id,
                inc.site_id,
                inc.vendor,
                inc.cluster,
                inc.classification,
                timezone === "UTC" ? inc.start_utc : inc.start_ist,
                timezone === "UTC" ? inc.end_utc : inc.end_ist,
                timezone,
                inc.duration_minutes,
                inc.affected_cells.join("; "),
                inc.maintenance_ticket ?? "",
              ])
            );
          }}
          className="inline-flex items-center gap-1.5 px-3 py-2 text-xs font-semibold rounded-lg border border-[var(--brand-border)] bg-[var(--brand-blue-light)] text-[var(--brand-primary-dark)] hover:bg-[#DFE9FF] disabled:opacity-50 transition-colors"
        >
          <Download className="h-3.5 w-3.5" />
          <span>Export CSV ({incidents.length})</span>
        </button>
      </div>

      {error && (
        <div className="bg-red-50 border border-red-200 text-red-800 px-4 py-3 rounded-lg text-sm">
          {error}
        </div>
      )}

      {/* Main Table + Detail Drawer */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
        <div
          className={`${
            selected ? "lg:col-span-2" : "lg:col-span-3"
          } bg-[var(--brand-card)] rounded-xl border border-[var(--brand-border)] shadow-xs overflow-hidden`}
        >
          <div
            className="overflow-x-auto max-h-[640px]"
            role="region"
            aria-label="Merged site incidents"
            tabIndex={0}
          >
            <table className="w-full text-xs text-left border-collapse">
              <thead className="bg-[var(--brand-bg)] border-b border-[var(--brand-border)] text-[var(--brand-text-secondary)] sticky top-0 z-10">
                <tr>
                  <th scope="col" className="px-4 py-3 font-semibold">
                    Incident ID
                  </th>
                  <th scope="col" className="px-4 py-3 font-semibold">
                    Site
                  </th>
                  <th scope="col" className="px-4 py-3 font-semibold">
                    Class
                  </th>
                  <th
                    scope="col"
                    aria-sort={
                      sortBy === "start_epoch"
                        ? order === "asc"
                          ? "ascending"
                          : "descending"
                        : undefined
                    }
                    className="p-0 font-semibold"
                  >
                    <button
                      type="button"
                      aria-description="Sortable"
                      onClick={() => toggleSort("start_epoch")}
                      className="w-full px-4 py-3 flex items-center gap-1 text-left hover:bg-slate-100"
                    >
                      <span>Start ({timezone})</span>
                      {sortBy === "start_epoch" &&
                        (order === "asc" ? (
                          <ArrowUp className="h-3.5 w-3.5" aria-hidden="true" />
                        ) : (
                          <ArrowDown className="h-3.5 w-3.5" aria-hidden="true" />
                        ))}
                    </button>
                  </th>
                  <th scope="col" className="px-4 py-3 font-semibold">
                    End ({timezone})
                  </th>
                  <th
                    scope="col"
                    aria-sort={
                      sortBy === "duration_minutes"
                        ? order === "asc"
                          ? "ascending"
                          : "descending"
                        : undefined
                    }
                    className="p-0 font-semibold"
                  >
                    <button
                      type="button"
                      aria-description="Sortable"
                      onClick={() => toggleSort("duration_minutes")}
                      className="w-full px-4 py-3 flex items-center justify-end gap-1 hover:bg-slate-100"
                    >
                      <span>Duration</span>
                      {sortBy === "duration_minutes" &&
                        (order === "asc" ? (
                          <ArrowUp className="h-3.5 w-3.5" aria-hidden="true" />
                        ) : (
                          <ArrowDown className="h-3.5 w-3.5" aria-hidden="true" />
                        ))}
                    </button>
                  </th>
                  <th scope="col" className="px-4 py-3 font-semibold">
                    Affected Cells
                  </th>
                  <th scope="col" className="px-4 py-3 font-semibold">
                    Ticket
                  </th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {loading ? (
                  <tr>
                    <td colSpan={8} className="px-4 py-8 text-center text-slate-500">
                      Loading incidents...
                    </td>
                  </tr>
                ) : incidents.length === 0 ? (
                  <tr>
                    <td colSpan={8} className="px-4 py-8 text-center text-slate-500">
                      No incidents match the active filters.
                    </td>
                  </tr>
                ) : (
                  incidents.map((inc) => {
                    const isSelected = selected?.incident_id === inc.incident_id;
                    return (
                      <tr
                        key={inc.incident_id}
                        onClick={() => setSelected(inc)}
                        className={`cursor-pointer transition-colors ${
                          isSelected
                            ? "bg-[var(--brand-blue-light)]"
                            : "hover:bg-[#F8F9FD]"
                        }`}
                      >
                        <td className="px-4 py-3 font-mono font-semibold text-slate-900">
                          {inc.incident_id}
                        </td>
                        <td className="px-4 py-3">
                          <div className="font-medium text-slate-900">{inc.site_id}</div>
                          <div className="text-[11px] text-slate-500">
                            {inc.vendor} · {inc.cluster}
                          </div>
                        </td>
                        <td className="px-4 py-3">
                          <span
                            className={`inline-flex px-2 py-0.5 rounded-full text-[11px] font-semibold capitalize ${
                              inc.classification === "planned"
                                ? "bg-blue-100 text-blue-800"
                                : "bg-red-100 text-red-800"
                            }`}
                          >
                            {inc.classification}
                          </span>
                        </td>
                        <td className="px-4 py-3 whitespace-nowrap text-slate-700">
                          {formatTimestamp(inc.start_utc, inc.start_ist, timezone)}
                        </td>
                        <td className="px-4 py-3 whitespace-nowrap text-slate-700">
                          {formatTimestamp(inc.end_utc, inc.end_ist, timezone)}
                        </td>
                        <td className="px-4 py-3 text-right font-semibold text-slate-900">
                          {inc.duration_minutes} min
                        </td>
                        <td className="px-4 py-3 font-mono text-slate-700">
                          {inc.affected_cells.join(", ")}
                        </td>
                        <td className="px-4 py-3 font-mono text-slate-600">
                          {inc.maintenance_ticket ?? "—"}
                        </td>
                      </tr>
                    );
                  })
                )}
              </tbody>
            </table>
          </div>
        </div>

        {/* Selected Incident Detail Panel */}
        {selected && (
          <aside className="bg-[var(--brand-card)] rounded-xl border border-[var(--brand-border)] p-5 shadow-xs space-y-4 h-fit">
            <div className="flex items-start justify-between gap-2">
              <div>
                <div className="flex items-center gap-2">
                  <span className="font-mono font-bold text-base text-slate-900">
                    {selected.incident_id}
                  </span>
                  <span
                    className={`px-2 py-0.5 rounded-full text-xs font-semibold capitalize ${
                      selected.classification === "planned"
                        ? "bg-blue-100 text-blue-800"
                        : "bg-red-100 text-red-800"
                    }`}
                  >
                    {selected.classification}
                  </span>
                </div>
                <p className="text-xs text-slate-500 mt-0.5">
                  Site {selected.site_id} · {selected.vendor} · {selected.cluster}
                </p>
              </div>
              <button
                type="button"
                onClick={() => setSelected(null)}
                aria-label="Close incident details"
                className="p-1 rounded-lg text-slate-400 hover:text-slate-700 hover:bg-slate-100"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <div className="bg-[var(--brand-bg)] rounded-lg p-3 text-xs space-y-1.5 border border-[var(--brand-border)]">
              <div className="flex justify-between">
                <span className="text-slate-500">Start ({timezone})</span>
                <span className="font-medium text-slate-900">
                  {formatTimestamp(selected.start_utc, selected.start_ist, timezone)}
                </span>
              </div>
              <div className="flex justify-between">
                <span className="text-slate-500">End ({timezone})</span>
                <span className="font-medium text-slate-900">
                  {formatTimestamp(selected.end_utc, selected.end_ist, timezone)}
                </span>
              </div>
              <div className="flex justify-between">
                <span className="text-slate-500">Merged Duration</span>
                <span className="font-semibold text-slate-900">
                  {selected.duration_minutes} minutes
                </span>
              </div>
              <div className="flex justify-between">
                <span className="text-slate-500">Maintenance Ticket</span>
                <span className="font-mono font-medium text-slate-900">
                  {selected.maintenance_ticket ?? "None"}
                </span>
              </div>
            </div>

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
                  site: selected.site_id,
                  startSlot: Math.max(0, hlStart - 6),
                  endSlot: Math.min(totalSlots, hlEnd + 6),
                  highlightStartSlot: hlStart,
                  highlightEndSlot: hlEnd,
                  label: `${selected.incident_id} · ${selected.site_id}`,
                });
              }}
              className="w-full inline-flex items-center justify-center gap-2 px-3 py-2 rounded-lg text-xs font-semibold bg-[var(--brand-primary-dark)] text-white hover:opacity-95 transition-opacity"
            >
              <Grid3x3 className="h-3.5 w-3.5" />
              <span>View on Heatmap</span>
            </button>

            <div>
              <h4 className="text-xs font-semibold uppercase tracking-wider text-[var(--brand-text-secondary)] mb-1.5">
                Classification Explanation
              </h4>
              <p className="text-xs text-[var(--brand-text)] leading-relaxed bg-[var(--brand-lavender)] border border-[var(--brand-border)] rounded-lg p-3">
                {selected.classification_reason}
              </p>
            </div>

            <div>
              <h4 className="text-xs font-semibold uppercase tracking-wider text-slate-500 mb-1.5">
                Affected Cells ({selected.affected_cell_count})
              </h4>
              <div className="flex flex-wrap gap-1.5">
                {selected.affected_cells.map((cid) => (
                  <span
                    key={cid}
                    className="px-2 py-1 rounded bg-slate-100 text-slate-800 font-mono text-xs"
                  >
                    {cid}
                  </span>
                ))}
              </div>
            </div>

            <div>
              <h4 className="text-xs font-semibold uppercase tracking-wider text-slate-500 mb-2">
                Underlying Cell Outage Evidence ({selected.evidence.length} runs)
              </h4>
              <div className="space-y-2 max-h-60 overflow-y-auto pr-1">
                {selected.evidence.map((ev, i) => (
                  <div
                    key={`${ev.cell_id}-${i}`}
                    className="text-xs border border-slate-200 rounded-lg p-2.5 space-y-1"
                  >
                    <div className="flex items-center justify-between font-mono font-semibold text-slate-900">
                      <span>{ev.cell_id}</span>
                      <span className="text-slate-600 font-sans">
                        {ev.duration_minutes}m ({ev.down_intervals} intervals)
                      </span>
                    </div>
                    <div className="text-[11px] text-slate-500">
                      {formatTimestamp(ev.start_utc, ev.start_ist, timezone)} →{" "}
                      {formatTimestamp(ev.end_utc, ev.end_ist, timezone)}
                    </div>
                  </div>
                ))}
              </div>
            </div>
          </aside>
        )}
      </div>
    </div>
  );
};
