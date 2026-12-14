import React, { useEffect, useMemo, useRef, useState } from "react";
import { Search } from "lucide-react";
import { api } from "../services/api";
import type { HeatmapCellRow, HeatmapResponse, TimezoneMode } from "../types/api";
import { formatTimestamp } from "../utils/format";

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
    ctx.fillStyle = "#f8fafc";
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
      <div className="bg-white rounded-xl border border-slate-200 p-4 shadow-xs space-y-3">
        <div className="flex flex-wrap items-center gap-3">
          <div className="relative flex-1 min-w-[200px]">
            <Search className="h-4 w-4 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2" />
            <input
              type="text"
              value={cellSearch}
              onChange={(e) => setCellSearch(e.target.value)}
              placeholder="Search cell ID (e.g. MH8811-1)..."
              className="w-full pl-9 pr-3 py-2 text-sm border border-slate-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-500"
            />
          </div>

          <input
            type="text"
            value={siteSearch}
            onChange={(e) => setSiteSearch(e.target.value)}
            placeholder="Filter site ID (e.g. MH8811)..."
            className="w-48 px-3 py-2 text-sm border border-slate-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-500"
          />

          <select
            aria-label="Filter by vendor"
            value={vendor}
            onChange={(e) => setVendor(e.target.value)}
            className="px-3 py-2 text-xs font-medium border border-slate-200 rounded-lg bg-white text-slate-700"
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
            className="px-3 py-2 text-xs font-medium border border-slate-200 rounded-lg bg-white text-slate-700"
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
      <div className="bg-white rounded-xl border border-slate-200 shadow-xs overflow-hidden">
        {/* Time X-Axis Header */}
        <div className="flex border-b border-slate-200 bg-slate-50 text-[11px] font-medium text-slate-600">
          <div className="w-44 shrink-0 px-3 py-2 border-r border-slate-200 font-semibold text-slate-700">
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
                        <div
                          key={cell.cell_id}
                          style={{ height: `${ROW_HEIGHT}px` }}
                          className="px-2.5 flex items-center justify-between text-[10px] border-b border-slate-100 leading-none"
                        >
                          <span className="font-mono font-medium text-slate-800 truncate">
                            {cell.cell_id}
                          </span>
                          <span className="text-slate-400 text-[9px]">
                            {cell.vendor[0]}·{cell.cluster}
                          </span>
                        </div>
                      ))}
                  </div>
                </div>

                {/* Canvas Grid */}
                <div ref={canvasWrapRef} className="flex-1 relative overflow-hidden">
                  <canvas
                    ref={canvasRef}
                    onMouseMove={handleCanvasMouseMove}
                    onMouseLeave={() => setHoverInfo(null)}
                    style={{
                      width: `${canvasWidth}px`,
                      height: `${VIEWPORT_HEIGHT}px`,
                      display: "block",
                      cursor: "crosshair",
                    }}
                  />

                  {hoverInfo && data && (
                    <div
                      className="pointer-events-none absolute z-20 bg-slate-900 text-white text-xs rounded-lg px-3 py-2 shadow-lg border border-slate-700 space-y-1 min-w-[210px]"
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
    </div>
  );
};
