import type { Run, RunRequest } from "../api/public";
import { median } from "./timing";

export const SLOT_S = 2;
// A run takes about 26 seconds, so the axis stands still while it goes.
const AXIS_S = 30;
const AXIS_STEP_S = 6;

const sum = (values: number[]) => values.reduce((total, value) => total + value, 0);
const answered = (request: RunRequest) => request.status === "ok";

/** Seconds from the start of the run to the end of this request. */
export const endedAt = (run: Run, request: RunRequest) =>
  Math.max(0, (Date.parse(request.created_at) - Date.parse(run.started_at)) / 1000);

export function axisSeconds(run: Run): number {
  const last = Math.max(0, ...run.refused_at, ...run.requests.map((r) => endedAt(run, r)));
  return Math.max(AXIS_S, Math.ceil(last / AXIS_STEP_S) * AXIS_STEP_S);
}

export type Slot = { from: number; answered: number; failed: number; refused: number; median: number | null };

/** The run in steps of SLOT_S seconds, empty ones included. */
export function slots(run: Run): Slot[] {
  const count = axisSeconds(run) / SLOT_S;
  const slotOf = (seconds: number) => Math.min(count - 1, Math.floor(seconds / SLOT_S));
  return Array.from({ length: count }, (_, index) => {
    const requests = run.requests.filter((r) => slotOf(endedAt(run, r)) === index);
    const good = requests.filter(answered).length;
    return {
      from: index * SLOT_S,
      answered: good,
      failed: requests.length - good,
      refused: run.refused_at.filter((seconds) => slotOf(seconds) === index).length,
      median: median(requests.map((r) => r.total_ms)),
    };
  });
}

export function totals({ requests, refused_at }: Run) {
  const good = requests.filter(answered).length;
  return {
    requests: requests.length + refused_at.length,
    answered: good,
    failed: requests.length - good,
    refused: refused_at.length,
    failovers: sum(requests.map((r) => r.failovers)),
    read: sum(requests.map((r) => r.prompt_tokens)),
    written: sum(requests.map((r) => r.completion_tokens)),
  };
}

export type ProviderShare = { name: string; answered: number; failed: number; median: number | null };

/** There are two simulated providers, so a request that failed over has failed at the other one. */
export const byProvider = ({ requests }: Run, names: string[]): ProviderShare[] =>
  names.map((name) => {
    const good = requests.filter((r) => r.provider === name && answered(r));
    return {
      name,
      answered: good.length,
      failed: requests.filter((r) => (r.provider === name ? !answered(r) : r.failovers > 0)).length,
      median: median(good.map((r) => r.total_ms)),
    };
  });

export function tokensByModel({ requests }: Run): { model: string; tokens: number }[] {
  const tokens = new Map<string, number>();
  for (const r of requests) {
    if (r.model) tokens.set(r.model, (tokens.get(r.model) ?? 0) + r.prompt_tokens + r.completion_tokens);
  }
  return [...tokens].map(([model, count]) => ({ model, tokens: count })).sort((a, b) => b.tokens - a.tokens);
}

const ago = new Intl.RelativeTimeFormat("en-GB");
const UNITS = [["day", 86_400], ["hour", 3_600], ["minute", 60]] as const;

/** Both times come from the server, because a visitor's clock can be wrong. */
export function timeAgo(at: string, now: string): string {
  const seconds = (Date.parse(now) - Date.parse(at)) / 1000;
  const unit = UNITS.find(([, size]) => seconds >= size);
  return unit ? ago.format(-Math.floor(seconds / unit[1]), unit[0]) : "just now";
}
