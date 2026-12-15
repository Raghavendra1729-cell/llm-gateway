const LOCALE = "en-GB";

export const readable = (value: string) => {
  const spaced = value.replaceAll("_", " ");
  return spaced.charAt(0).toUpperCase() + spaced.slice(1);
};

export const formatNumber = (value: number) => value.toLocaleString(LOCALE);

export function formatMs(value: number | null): string {
  if (value === null) return "–";
  if (value < 1000) return `${formatNumber(Math.round(value))} ms`;
  return `${(value / 1000).toLocaleString(LOCALE, { maximumFractionDigits: 2 })} s`;
}

export const clock = (iso: string) => new Date(iso).toLocaleTimeString(LOCALE);

export const hourMinute = (at: number) =>
  new Date(at).toLocaleTimeString(LOCALE, { hour: "2-digit", minute: "2-digit" });

export function dateTime(iso: string): string {
  const date = new Date(iso);
  return `${date.toLocaleDateString(LOCALE)} ${date.toLocaleTimeString(LOCALE)}`;
}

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
