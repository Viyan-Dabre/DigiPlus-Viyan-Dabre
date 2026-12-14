import React, { useEffect, useState } from "react";
import { Layout } from "./components/Layout";
import { DiagnosticsPage } from "./pages/DiagnosticsPage";
import { HeatmapPage } from "./pages/HeatmapPage";
import { IncidentsPage } from "./pages/IncidentsPage";
import { OverviewPage } from "./pages/OverviewPage";
import { SleepingCellsPage } from "./pages/SleepingCellsPage";
import { api } from "./services/api";
import type {
  HeatmapFocus,
  NavPage,
  SummaryResponse,
  TimezoneMode,
  TrafficPoint,
} from "./types/api";
import { formatTimestamp } from "./utils/format";

export const App: React.FC = () => {
  const [activePage, setActivePage] = useState<NavPage>("overview");
  const [timezone, setTimezone] = useState<TimezoneMode>("UTC");

  const [summaryData, setSummaryData] = useState<SummaryResponse | null>(null);
  const [trafficSeries, setTrafficSeries] = useState<TrafficPoint[]>([]);
  const [changeRequestApplied, setChangeRequestApplied] = useState(false);
  const [heatmapFocus, setHeatmapFocus] = useState<HeatmapFocus | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    setLoading(true);
    Promise.all([api.getSummary(), api.getTraffic(), api.getChangeRequest()])
      .then(([sRes, tRes, crRes]) => {
        if (!active) return;
        setSummaryData(sRes);
        setTrafficSeries(tRes.series);
        setChangeRequestApplied(Boolean(crRes.change_request.applied));
        setError(null);
      })
      .catch((err) => {
        if (!active) return;
        setError(
          err instanceof Error
            ? err.message
            : "Unable to connect to SignalShift backend API."
        );
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, []);

  const observationRange = summaryData
    ? `${formatTimestamp(
        summaryData.summary.observation_start_utc,
        summaryData.summary.observation_start_ist,
        timezone
      )} → ${formatTimestamp(
        summaryData.summary.observation_end_utc,
        summaryData.summary.observation_end_ist,
        timezone
      )}`
    : undefined;

  const vendors = summaryData?.filters.vendors ?? ["ALPHA", "BRAVO", "CHARLIE"];
  const clusters = summaryData?.filters.clusters ?? [];

  return (
    <Layout
      activePage={activePage}
      onNavigate={setActivePage}
      timezone={timezone}
      onTimezoneChange={setTimezone}
      observationRange={observationRange}
    >
      {loading ? (
        <div className="bg-[var(--brand-card)] rounded-xl border border-[var(--brand-border)] p-10 text-center text-sm text-[var(--brand-text-secondary)]">
          Loading SignalShift NOC telemetry...
        </div>
      ) : error || !summaryData ? (
        <div className="bg-red-50 border border-red-200 text-red-800 rounded-xl p-6 text-sm space-y-2">
          <div className="font-semibold">Backend Connection Error</div>
          <p>{error}</p>
        </div>
      ) : (
        <>
          {activePage === "overview" && (
            <OverviewPage
              summaryData={summaryData}
              trafficSeries={trafficSeries}
              timezone={timezone}
              changeRequestApplied={changeRequestApplied}
              onNavigate={setActivePage}
            />
          )}
          {activePage === "incidents" && (
            <IncidentsPage
              timezone={timezone}
              vendors={vendors}
              clusters={clusters}
            />
          )}
          {activePage === "heatmap" && (
            <HeatmapPage
              timezone={timezone}
              vendors={vendors}
              clusters={clusters}
            />
          )}
          {activePage === "sleeping" && (
            <SleepingCellsPage timezone={timezone} />
          )}
          {activePage === "diagnostics" && (
            <DiagnosticsPage timezone={timezone} />
          )}
        </>
      )}
    </Layout>
  );
};

export default App;
