import { readable } from "./format";

export type StatusTone = "plain" | "muted" | "warn" | "bad";

export type RequestStatus = { value: string; label: string; tone: StatusTone };

// The backend owns these names (app/services/chat.py and proxy.py).
export const REQUEST_STATUSES: RequestStatus[] = [
  { value: "ok", label: "Ok", tone: "plain" },
  { value: "upstream_error", label: "Upstream error", tone: "bad" },
  { value: "upstream_timeout", label: "Timed out", tone: "bad" },
  { value: "upstream_rejected", label: "Rejected by provider", tone: "bad" },
  { value: "no_provider_available", label: "No provider available", tone: "bad" },
  { value: "stream_error", label: "Stream broke", tone: "bad" },
  { value: "client_cancelled", label: "Cancelled", tone: "muted" },
];

const byValue = new Map(REQUEST_STATUSES.map((entry) => [entry.value, entry]));

export function requestStatus(value: string): RequestStatus {
  return byValue.get(value) ?? { value, label: readable(value), tone: "bad" };
}
