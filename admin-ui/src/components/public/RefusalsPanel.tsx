import type { PublicSummary } from "../../api/public";
import { formatNumber } from "../../lib/format";
import { REFUSAL_REASONS } from "../../lib/refusals";
import { Panel, Unavailable } from "./Panel";

const explanations: Record<string, string> = {
  rate_limited: "A key sent more requests or tokens per minute than its limit allows.",
  user_rate_limited: "One end user of a key went over their own per-minute limit.",
  budget_exceeded: "A key used up its daily token budget.",
  limiter_unavailable: "The rate limiter could not be reached, so the gateway refused instead of guessing.",
  usage_backlog_full: "Usage records were backing up, so new requests paused to avoid losing them.",
};

export function RefusalsPanel({ summary }: { summary: PublicSummary | undefined }) {
  const counts = summary?.refused ?? {};
  const max = Math.max(0, ...REFUSAL_REASONS.map((r) => counts[r.value] ?? 0));
  return (
    <Panel title="Refused requests" note="Turned away by the gateway before reaching any provider, last 24 hours">
      {summary === undefined ? (
        <Unavailable />
      ) : (
        <ul className="divide-y divide-rule">
          {REFUSAL_REASONS.map((reason) => {
            const count = counts[reason.value] ?? 0;
            return (
              <li key={reason.value} className="relative grid gap-x-6 gap-y-1 px-4 py-3 md:grid-cols-[minmax(0,1fr)_minmax(0,1fr)_3rem] md:items-center">
                <div>
                  <p className="font-medium">{reason.label}</p>
                  <p className="text-xs text-ink-3">{explanations[reason.value]}</p>
                </div>
                <div aria-hidden className="h-1 rounded-full bg-off-soft max-md:order-last">
                  <div className="h-1 rounded-full bg-warn" style={{ width: `${max > 0 ? (count / max) * 100 : 0}%` }} />
                </div>
                <p className={`font-semibold max-md:absolute max-md:right-4 max-md:top-3 md:text-right ${count > 0 ? "text-warn" : "text-ink-3"}`}>{formatNumber(count)}</p>
              </li>
            );
          })}
        </ul>
      )}
    </Panel>
  );
}
