import React, { useEffect, useMemo, useRef, useState } from "react";
import { Search, X } from "lucide-react";
import { api } from "../services/api";
import type {
  CellDetailResponse,
  HeatmapCellRow,
  HeatmapResponse,
  TimezoneMode,
} from "../types/api";
import { formatNumber, formatTimestamp } from "../utils/format";

interface HeatmapPageProps {
  timezone: TimezoneMode;
  vendors: string[];
  clusters: string[];
}

const STATE_COLOR_MAP: Record<string, { label: string; color: string }> = {
  G: { label: "Fully available", color: "#16a34a" },
  T: { label: "Partially available", color: "#0d9488" },
  R: { label: "Unplanned outage", color: "#dc2626" },
  B: { label: "Planned outage", color: "#2563eb" },
  A: { label: "Sleeping-cell suspect", color: "#d97706" },
  M: { label: "Missing reading", color: "#cbd5e1" },
  D: { label: "Decommissioned", color: "#334155" },
  P: { label: "Isolated down interval", color: "#7c3aed" },
};

const ROW_HEIGHT = 13;
const VIEWPORT_HEIGHT = 546;

interface HoverInfo {
  cell: HeatmapCellRow;
  slotIdx: number;
  code: string;
  x: number;
  y: number;
}

export const HeatmapPage: React.FC<HeatmapPageProps> = ({
  timezone,
  vendors,
  clusters,
}) => {
  const [data, setData] = useState<HeatmapResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [cellSearch, setCellSearch] = useState("");
  const [siteSearch, setSiteSearch] = useState("");
  const [vendor, setVendor] = useState("ALL");
  const [cluster, setCluster] = useState("ALL");

  const [scrollTop, setScrollTop] = useState(0);
  const [canvasWidth, setCanvasWidth] = useState(960);
  const [hoverInfo, setHoverInfo] = useState<HoverInfo | null>(null);
  const [selectedCell, setSelectedCell] = useState<CellDetailResponse | null>(null);
  const [cellLoading, setCellLoading] = useState(false);
  const [cellError, setCellError] = useState<string | null>(null);

  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const canvasWrapRef = useRef<HTMLDivElement | null>(null);
  const scrollContainerRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    let active = true;
    setLoading(true);
    api
      .getHeatmap({
        search: cellSearch.trim(),
        site: siteSearch.trim(),
        vendor,
        cluster,
      })
      .then((res) => {
        if (!active) return;
        setData(res);
        setError(null);
        setScrollTop(0);
        if (scrollContainerRef.current) {
          scrollContainerRef.current.scrollTop = 0;
        }
      })
      .catch((err) => {
        if (!active) return;
        setError(err instanceof Error ? err.message : "Failed to load heatmap");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [cellSearch, siteSearch, vendor, cluster]);

  // Observe canvas container width so X-axis fills available space cleanly
  useEffect(() => {
    const el = canvasWrapRef.current;
    if (!el) return;
    const ro = new ResizeObserver((entries) => {
      for (const entry of entries) {
        const w = Math.floor(entry.contentRect.width);
        if (w > 200) setCanvasWidth(w);
      }
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, [data]);

  const cells = data?.cells ?? [];
  const totalSlots = data?.grid.total_slots ?? 576;

  // Compute visible row range for virtualized rendering
  const visibleRange = useMemo(() => {
    const startIdx = Math.max(0, Math.floor(scrollTop / ROW_HEIGHT));
    const visibleCount = Math.ceil(VIEWPORT_HEIGHT / ROW_HEIGHT) + 1;
    const endIdx = Math.min(cells.length, startIdx + visibleCount);
    return { startIdx, endIdx };
  }, [scrollTop, cells.length]);

  // Draw visible rows onto HTML5 Canvas
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas || !data || totalSlots === 0) return;

    const dpr = window.devicePixelRatio || 1;
    const cssWidth = canvasWidth;
    const cssHeight = VIEWPORT_HEIGHT;
    canvas.width = Math.floor(cssWidth * dpr);
    canvas.height = Math.floor(cssHeight * dpr);

    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.fillStyle = "#F8F9FD";
    ctx.fillRect(0, 0, cssWidth, cssHeight);

    const slotWidth = cssWidth / totalSlots;
    const { startIdx, endIdx } = visibleRange;

    for (let r = startIdx; r < endIdx; r++) {
      const cell = cells[r];
      const y = r * ROW_HEIGHT - scrollTop;
      const rowStr = cell.heatmap_row;

      // Run-length encode contiguous same-state intervals to minimize fillRect calls
      let runStart = 0;
      let runCode = rowStr[0] || "M";
      for (let s = 1; s <= totalSlots; s++) {
        const code = s < totalSlots ? rowStr[s] : "";
        if (code !== runCode) {
          const info = STATE_COLOR_MAP[runCode] ?? STATE_COLOR_MAP.M;
          ctx.fillStyle = info.color;
          const x0 = Math.floor(runStart * slotWidth);
          const x1 = Math.ceil(s * slotWidth);
          ctx.fillRect(x0, y, Math.max(1, x1 - x0), ROW_HEIGHT - 1);
          runStart = s;
          runCode = code;
        }
      }
    }
  }, [data, cells, totalSlots, canvasWidth, scrollTop, visibleRange]);

  const timeTicks = useMemo(() => {
    if (!data || totalSlots === 0) return [];
    const utcList = data.grid.slot_timestamps_utc;
    const istList = data.grid.slot_timestamps_ist;
    const step = 72; // Every 6 hours (72 * 5min)
    const ticks: Array<{ idx: number; pct: number; label: string }> = [];
    for (let i = 0; i < totalSlots; i += step) {
      ticks.push({
        idx: i,
        pct: (i / totalSlots) * 100,
        label: formatTimestamp(utcList[i] ?? "", istList[i] ?? "", timezone, true),
      });
    }
    return ticks;
  }, [data, totalSlots, timezone]);

  const handleCanvasMouseMove = (e: React.MouseEvent<HTMLCanvasElement>) => {
    if (!data || cells.length === 0) return;
    const rect = e.currentTarget.getBoundingClientRect();
    const x = e.clientX - rect.left;
    const y = e.clientY - rect.top;

    const rowIdx = Math.floor((y + scrollTop) / ROW_HEIGHT);
    const slotIdx = Math.min(
      totalSlots - 1,
      Math.max(0, Math.floor((x / rect.width) * totalSlots))
    );

    if (rowIdx >= 0 && rowIdx < cells.length) {
      const cell = cells[rowIdx];
      const code = cell.heatmap_row[slotIdx] ?? "M";
      setHoverInfo({ cell, slotIdx, code, x, y });
    } else {
      setHoverInfo(null);
    }
  };

  return (
    <div className="space-y-4">
      {/* Filters & Legend */}
      <div className="bg-[var(--brand-card)] rounded-xl border border-[var(--brand-border)] p-4 shadow-xs space-y-3">
        <div className="flex flex-wrap items-center gap-3">
          <div className="relative flex-1 min-w-[200px]">
            <Search className="h-4 w-4 text-[var(--brand-text-secondary)] absolute left-3 top-1/2 -translate-y-1/2" />
            <input
              type="text"
              value={cellSearch}
              onChange={(e) => setCellSearch(e.target.value)}
              placeholder="Search cell ID (e.g. MH8811-1)..."
              className="w-full pl-9 pr-3 py-2 text-sm border border-[var(--brand-border)] rounded-lg focus:outline-none focus:ring-2 focus:ring-[var(--brand-primary)]"
            />
          </div>

          <input
            type="text"
            value={siteSearch}
            onChange={(e) => setSiteSearch(e.target.value)}
            placeholder="Filter site ID (e.g. MH8811)..."
            className="w-48 px-3 py-2 text-sm border border-[var(--brand-border)] rounded-lg focus:outline-none focus:ring-2 focus:ring-[var(--brand-primary)]"
          />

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

          <div className="text-xs font-medium text-slate-600 ml-auto">
            Showing {cells.length} cells × {totalSlots} intervals (
            {(cells.length * totalSlots).toLocaleString()} positions)
          </div>
        </div>

        {/* Colour Legend */}
        <div className="flex flex-wrap items-center gap-x-4 gap-y-2 pt-2 border-t border-slate-100 text-xs">
          <span className="font-semibold text-slate-600">Legend:</span>
          {Object.entries(STATE_COLOR_MAP).map(([code, item]) => (
            <div key={code} className="flex items-center gap-1.5">
              <span
                className="inline-block h-3 w-3 rounded-xs shrink-0"
                style={{ backgroundColor: item.color }}
              />
              <span className="text-slate-700">{item.label}</span>
            </div>
          ))}
        </div>
      </div>

      {error && (
        <div className="bg-red-50 border border-red-200 text-red-800 px-4 py-3 rounded-lg text-sm">
          {error}
        </div>
      )}

      {/* Heatmap Matrix */}
      <div className="bg-[var(--brand-card)] rounded-xl border border-[var(--brand-border)] shadow-xs overflow-hidden">
        {/* Time X-Axis Header */}
        <div className="flex border-b border-[var(--brand-border)] bg-[var(--brand-bg)] text-[11px] font-medium text-[var(--brand-text-secondary)]">
          <div className="w-44 shrink-0 px-3 py-2 border-r border-[var(--brand-border)] font-semibold text-[var(--brand-text)]">
            Cell ID · Site · Vendor
          </div>
          <div className="flex-1 relative h-8 overflow-hidden">
            {timeTicks.map((t) => (
              <div
                key={t.idx}
                className="absolute top-0 bottom-0 border-l border-slate-200 pl-1.5 flex items-center whitespace-nowrap"
                style={{ left: `${t.pct}%` }}
              >
                {t.label}
              </div>
            ))}
          </div>
        </div>

        {loading && !data ? (
          <div className="h-[546px] flex items-center justify-center text-sm text-slate-500">
            Rendering cell health matrix...
          </div>
        ) : cells.length === 0 ? (
          <div className="h-48 flex items-center justify-center text-sm text-slate-500">
            No cells match the selected filters.
          </div>
        ) : (
          <div
            ref={scrollContainerRef}
            onScroll={(e) => setScrollTop(e.currentTarget.scrollTop)}
            className="overflow-y-auto relative"
            style={{ height: `${VIEWPORT_HEIGHT}px` }}
          >
            {/* Full virtual scroll height */}
            <div
              style={{
                height: `${Math.max(VIEWPORT_HEIGHT, cells.length * ROW_HEIGHT)}px`,
                position: "relative",
              }}
            >
              {/* Sticky visible viewport */}
              <div
                className="sticky top-0 left-0 flex"
                style={{ height: `${VIEWPORT_HEIGHT}px` }}
              >
                {/* Y-Axis cell labels */}
                <div className="w-44 shrink-0 border-r border-slate-200 bg-white overflow-hidden select-none">
                  <div
                    style={{
                      transform: `translateY(-${scrollTop % ROW_HEIGHT}px)`,
                    }}
                  >
                    {cells
                      .slice(visibleRange.startIdx, visibleRange.endIdx)
                      .map((cell) => (
                        <button
                          key={cell.cell_id}
                          type="button"
                          onClick={() => {
                            setCellLoading(true);
                            setCellError(null);
                            api
                              .getCellDetail(cell.cell_id)
                              .then(setSelectedCell)
                              .catch((err) =>
                                setCellError(
                                  err instanceof Error
                                    ? err.message
                                    : "Failed to load cell details"
                                )
                              )
                              .finally(() => setCellLoading(false));
                          }}
                          style={{ height: `${ROW_HEIGHT}px` }}
                          className={`w-full px-2.5 flex items-center justify-between text-[10px] border-b border-[var(--brand-border)] leading-none text-left hover:bg-[var(--brand-blue-light)] ${
                            selectedCell?.cell.cell_id === cell.cell_id
                              ? "bg-[var(--brand-blue-light)] text-[var(--brand-primary-dark)]"
                              : ""
                          }`}
                        >
                          <span className="font-mono font-medium text-slate-800 truncate">
                            {cell.cell_id}
                          </span>
                          <span className="text-slate-400 text-[9px]">
                            {cell.vendor[0]}·{cell.cluster}
                          </span>
                        </button>
                      ))}
                  </div>
                </div>

                {/* Canvas Grid */}
                <div ref={canvasWrapRef} className="flex-1 relative overflow-hidden">
                  <canvas
                    ref={canvasRef}
                    onMouseMove={handleCanvasMouseMove}
                    onMouseLeave={() => setHoverInfo(null)}
                    onClick={() => {
                      if (!hoverInfo) return;
                      setCellLoading(true);
                      setCellError(null);
                      api
                        .getCellDetail(hoverInfo.cell.cell_id)
                        .then(setSelectedCell)
                        .catch((err) =>
                          setCellError(
                            err instanceof Error
                              ? err.message
                              : "Failed to load cell details"
                          )
                        )
                        .finally(() => setCellLoading(false));
                    }}
                    style={{
                      width: `${canvasWidth}px`,
                      height: `${VIEWPORT_HEIGHT}px`,
                      display: "block",
                      cursor: "crosshair",
                    }}
                  />

                  {hoverInfo && data && (
                    <div
                      className="pointer-events-none absolute z-20 bg-[var(--brand-sidebar)] text-white text-xs rounded-lg px-3 py-2 shadow-lg border border-[#2B3359] space-y-1 min-w-[210px]"
                      style={{
                        left: `${Math.min(canvasWidth - 230, Math.max(8, hoverInfo.x + 14))}px`,
                        top: `${Math.min(VIEWPORT_HEIGHT - 95, Math.max(8, hoverInfo.y + 12))}px`,
                      }}
                    >
                      <div className="flex items-center justify-between gap-3">
                        <span className="font-mono font-bold text-white">
                          {hoverInfo.cell.cell_id}
                        </span>
                        <span className="text-[11px] text-slate-300">
                          {hoverInfo.cell.vendor} · {hoverInfo.cell.cluster}
                        </span>
                      </div>
                      <div className="text-[11px] text-slate-300">
                        {formatTimestamp(
                          data.grid.slot_timestamps_utc[hoverInfo.slotIdx] ?? "",
                          data.grid.slot_timestamps_ist[hoverInfo.slotIdx] ?? "",
                          timezone
                        )}
                      </div>
                      <div className="flex items-center gap-2 pt-0.5 font-medium">
                        <span
                          className="inline-block h-2.5 w-2.5 rounded-xs"
                          style={{
                            backgroundColor:
                              (STATE_COLOR_MAP[hoverInfo.code] ?? STATE_COLOR_MAP.M)
                                .color,
                          }}
                        />
                        <span>
                          {
                            (STATE_COLOR_MAP[hoverInfo.code] ?? STATE_COLOR_MAP.M)
                              .label
                          }
                        </span>
                      </div>
                    </div>
                  )}
                </div>
              </div>
            </div>
          </div>
        )}
      </div>
      {/* Selected Cell Drilldown Panel */}
      {(cellLoading || cellError || selectedCell) && (
        <section className="bg-[var(--brand-card)] rounded-xl border border-[var(--brand-border)] p-5 shadow-xs space-y-4">
          {cellError ? (
            <div className="text-xs text-red-700 bg-red-50 border border-red-200 rounded-lg p-3">
              {cellError}
            </div>
          ) : cellLoading && !selectedCell ? (
            <div className="text-xs text-slate-500">Loading cell telemetry...</div>
          ) : (
            selectedCell && (
              <>
                <div className="flex items-start justify-between gap-3">
                  <div>
                    <div className="flex items-center gap-2">
                      <h3 className="font-mono font-bold text-base text-slate-900">
                        {selectedCell.cell.cell_id}
                      </h3>
                      <span className="px-2 py-0.5 rounded bg-slate-100 text-slate-700 text-xs font-medium">
                        {selectedCell.cell.site_id} · {selectedCell.cell.vendor} ·{" "}
                        {selectedCell.cell.cluster} · {selectedCell.cell.band_mhz} MHz
                      </span>
                      <span
                        className={`px-2 py-0.5 rounded-full text-xs font-semibold capitalize ${
                          selectedCell.cell.status === "decommissioned"
                            ? "bg-slate-200 text-slate-800"
                            : "bg-emerald-100 text-emerald-800"
                        }`}
                      >
                        {selectedCell.cell.status}
                      </span>
                      {selectedCell.cell.is_sleeping_suspect && (
                        <span className="px-2 py-0.5 rounded-full text-xs font-semibold bg-amber-100 text-amber-800">
                          Sleeping Suspect
                        </span>
                      )}
                    </div>
                    {selectedCell.cell.decommissioned_at_utc && (
                      <p className="text-xs text-slate-500 mt-1">
                        Decommissioned at {selectedCell.cell.decommissioned_at_utc} (
                        {selectedCell.cell.expected_retired} retired intervals)
                      </p>
                    )}
                  </div>
                  <button
                    type="button"
                    onClick={() => setSelectedCell(null)}
                    aria-label="Close cell inspection"
                    className="p-1 rounded-lg text-slate-400 hover:text-slate-700 hover:bg-slate-100"
                  >
                    <X className="h-4 w-4" />
                  </button>
                </div>

                <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-3 text-xs bg-slate-50 rounded-lg p-3 border border-slate-100">
                  <div>
                    <div className="text-slate-500">Traffic</div>
                    <div className="font-bold text-slate-900 mt-0.5">
                      {selectedCell.cell.total_gb.toFixed(2)} GB
                    </div>
                  </div>
                  <div>
                    <div className="text-slate-500">Mean PRB</div>
                    <div className="font-bold text-slate-900 mt-0.5">
                      {selectedCell.cell.mean_prb !== null
                        ? `${selectedCell.cell.mean_prb.toFixed(2)}%`
                        : "—"}
                    </div>
                  </div>
                  <div>
                    <div className="text-slate-500">Completeness</div>
                    <div className="font-bold text-slate-900 mt-0.5">
                      {selectedCell.cell.completeness_pct.toFixed(2)}% (
                      {selectedCell.cell.missing_readings} missing)
                    </div>
                  </div>
                  <div>
                    <div className="text-slate-500">Counter Resets</div>
                    <div className="font-bold text-slate-900 mt-0.5">
                      {selectedCell.cell.counter_resets}
                    </div>
                  </div>
                  <div>
                    <div className="text-slate-500">Down Intervals</div>
                    <div className="font-bold text-slate-900 mt-0.5">
                      {selectedCell.cell.down_intervals} ({selectedCell.cell.isolated_down_intervals} isolated)
                    </div>
                  </div>
                  <div>
                    <div className="text-slate-500">Site Incidents</div>
                    <div className="font-bold text-slate-900 mt-0.5">
                      {selectedCell.incidents.length}
                    </div>
                  </div>
                </div>

                {selectedCell.incidents.length > 0 && (
                  <div className="text-xs space-y-1.5">
                    <div className="font-semibold text-slate-700">
                      Outage Incidents Affecting {selectedCell.cell.cell_id}
                    </div>
                    <div className="flex flex-wrap gap-2">
                      {selectedCell.incidents.map((inc) => (
                        <span
                          key={inc.incident_id}
                          className={`px-2.5 py-1 rounded border ${
                            inc.classification === "planned"
                              ? "bg-blue-50 border-blue-200 text-blue-800"
                              : "bg-red-50 border-red-200 text-red-800"
                          }`}
                        >
                          {inc.incident_id} ({inc.classification}, {inc.duration_minutes}m ·{" "}
                          {formatTimestamp(inc.start_utc, inc.start_ist, timezone, true)})
                        </span>
                      ))}
                    </div>
                  </div>
                )}

                {selectedCell.sleeping_detail && (
                  <div className="text-xs bg-amber-50 border border-amber-200 text-amber-900 rounded-lg p-3">
                    {selectedCell.sleeping_detail.explanation}
                  </div>
                )}

                <div className="text-[11px] text-slate-400">
                  Expected active intervals: {formatNumber(selectedCell.cell.expected_active)} ·
                  Actual active readings: {formatNumber(selectedCell.cell.actual_active_readings)}
                </div>
              </>
            )
          )}
        </section>
      )}
    </div>
  );
};
