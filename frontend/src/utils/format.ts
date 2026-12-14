import type { TimezoneMode } from "../types/api";

export function formatTimestamp(
  utcIso: string,
  istIso: string,
  tz: TimezoneMode,
  compact = false
): string {
  const raw = tz === "UTC" ? utcIso : istIso;
  if (!raw) return "—";
  if (!compact) {
    return raw.replace("T", " ").replace("Z", " UTC").replace("+05:30", " IST");
  }
  // e.g. "Dec 07 14:30"
  const datePart = raw.slice(5, 10); // MM-DD
  const timePart = raw.slice(11, 16); // HH:MM
  return `${datePart} ${timePart}`;
}

export function formatBytes(bytes: number | null | undefined): string {
  if (bytes === null || bytes === undefined) return "—";
  if (bytes >= 1_000_000_000) {
    return `${(bytes / 1_000_000_000).toFixed(2)} GB`;
  }
  if (bytes >= 1_000_000) {
    return `${(bytes / 1_000_000).toFixed(2)} MB`;
  }
  if (bytes >= 1_000) {
    return `${(bytes / 1_000).toFixed(1)} KB`;
  }
  return `${bytes} B`;
}

export function formatNumber(n: number | null | undefined): string {
  if (n === null || n === undefined) return "—";
  return n.toLocaleString("en-US");
}
