import type {
  AnswersResponse,
  ApiEnvelope,
  CellDetailResponse,
  ChangeRequestResponse,
  HeatmapResponse,
  Incident,
  PipelineStatsResponse,
  SleepingCellSuspect,
  SummaryResponse,
  TrafficPoint,
} from "../types/api";

async function fetchApi<T>(url: string): Promise<T> {
  const res = await fetch(url);
  const body = (await res.json()) as ApiEnvelope<T> & {
    error?: { code: number; message: string };
  };
  if (!res.ok) {
    throw new Error(body.error?.message || `API request failed (${res.status})`);
  }
  return body.data;
}

export const api = {
  getSummary: () => fetchApi<SummaryResponse>("/api/summary"),
  getAnswers: () => fetchApi<AnswersResponse>("/api/answers"),
  getTraffic: () =>
    fetchApi<{
      series: TrafficPoint[];
      count: number;
      total_bytes: number;
      total_gb: number;
    }>("/api/traffic"),
  getIncidents: (params: {
    classification?: string;
    vendor?: string;
    cluster?: string;
    search?: string;
    sort_by?: string;
    order?: string;
  }) => {
    const qs = new URLSearchParams();
    if (params.classification && params.classification !== "all") {
      qs.set("classification", params.classification);
    }
    if (params.vendor && params.vendor !== "ALL") {
      qs.set("vendor", params.vendor);
    }
    if (params.cluster && params.cluster !== "ALL") {
      qs.set("cluster", params.cluster);
    }
    if (params.search) {
      qs.set("search", params.search);
    }
    if (params.sort_by) {
      qs.set("sort_by", params.sort_by);
    }
    if (params.order) {
      qs.set("order", params.order);
    }
    const query = qs.toString();
    return fetchApi<{
      incidents: Incident[];
      count: number;
      totals: { all: number; planned: number; unplanned: number };
    }>(`/api/incidents${query ? `?${query}` : ""}`);
  },
  getHeatmap: (params: {
    search?: string;
    site?: string;
    vendor?: string;
    cluster?: string;
  }) => {
    const qs = new URLSearchParams();
    if (params.search) qs.set("search", params.search);
    if (params.site) qs.set("site", params.site);
    if (params.vendor && params.vendor !== "ALL") qs.set("vendor", params.vendor);
    if (params.cluster && params.cluster !== "ALL") qs.set("cluster", params.cluster);
    const query = qs.toString();
    return fetchApi<HeatmapResponse>(`/api/heatmap${query ? `?${query}` : ""}`);
  },
  getSleepingCells: (params?: {
    vendor?: string;
    cluster?: string;
    search?: string;
  }) => {
    const qs = new URLSearchParams();
    if (params?.vendor && params.vendor !== "ALL") qs.set("vendor", params.vendor);
    if (params?.cluster && params?.cluster !== "ALL") qs.set("cluster", params.cluster);
    if (params?.search) qs.set("search", params.search);
    const query = qs.toString();
    return fetchApi<{ suspects: SleepingCellSuspect[]; count: number }>(
      `/api/sleeping-cells${query ? `?${query}` : ""}`
    );
  },
  getPipelineStats: () => fetchApi<PipelineStatsResponse>("/api/pipeline/stats"),
  getChangeRequest: () => fetchApi<ChangeRequestResponse>("/api/change-request"),
  getCellDetail: (cellId: string) =>
    fetchApi<CellDetailResponse>(`/api/cells/${encodeURIComponent(cellId)}`),
};
