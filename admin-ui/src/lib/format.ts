const LOCALE = "en-GB";

export const readable = (value: string) => {
  const spaced = value.replaceAll("_", " ");
  return spaced.charAt(0).toUpperCase() + spaced.slice(1);
};

export const formatNumber = (value: number) => value.toLocaleString(LOCALE);

export function formatCompact(value: number): string {
  const units: [number, string][] = [[1e9, "B"], [1e6, "M"], [1e3, "k"]];
  for (const [size, suffix] of units) {
    if (Math.abs(value) >= size) {
      const scaled = value / size;
      const text = scaled >= 100 ? Math.round(scaled).toString() : scaled.toFixed(1).replace(/\.0$/, "");
      return `${text}${suffix}`;
    }
  }
  return formatNumber(value);
}

export const formatPercent = (rate: number | null): string =>
  rate === null ? "–" : `${(rate * 100).toLocaleString(LOCALE, { maximumFractionDigits: 1 })}%`;

export function formatMs(value: number | null): string {
  if (value === null) return "–";
  if (value < 1000) return `${formatNumber(Math.round(value))} ms`;
  return `${(value / 1000).toLocaleString(LOCALE, { maximumFractionDigits: 2 })} s`;
}

export function formatTime(at: string | number, now: number = Date.now()): string {
  const date = new Date(at);
  const today = new Date(now);
  const time = date.toLocaleTimeString(LOCALE, { hour: "2-digit", minute: "2-digit", second: "2-digit" });
  if (date.toDateString() === today.toDateString()) return time;
  const year = date.getFullYear() === today.getFullYear() ? undefined : "numeric";
  return `${date.toLocaleDateString(LOCALE, { day: "numeric", month: "short", year })} ${time}`;
}

export const fullTime = (at: string | number) =>
  new Date(at).toLocaleString(LOCALE, { dateStyle: "medium", timeStyle: "long" });

export function relativeTime(iso: string | null, now: number): string {
  if (!iso) return "–";
  const seconds = Math.max(0, Math.round((now - new Date(iso).getTime()) / 1000));
  if (seconds < 60) return `${seconds}s ago`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes}m ago`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours}h ${minutes % 60}m ago`;
  return `${Math.floor(hours / 24)}d ago`;
}

export const shortId = (id: string) => (id.length > 12 ? `${id.slice(0, 12)}…` : id);

export const openRequestLabel = (requestId: string) => `, open request ${requestId}`;
