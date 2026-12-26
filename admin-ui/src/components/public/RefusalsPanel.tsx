import type { PublicSummary } from "../../api/public";
import { REFUSAL_REASONS } from "../../lib/refusals";
import { CountList } from "./CountList";
import { Panel, Unavailable } from "./Panel";

const explanations: Record<string, string> = {
  rate_limited: "A key went over its per-minute limit.",
  user_rate_limited: "One user went over their own per-minute limit.",
  budget_exceeded: "A key used up its daily token budget.",
  limiter_unavailable: "The limiter was unreachable, so the gateway refused to guess.",
  usage_backlog_full: "Usage records were backing up, so new requests paused.",
};

export function RefusalsPanel({ summary }: { summary: PublicSummary | undefined }) {
  const reasons = REFUSAL_REASONS.map((reason) => ({
    key: reason.value,
    label: reason.label,
    help: explanations[reason.value],
    count: summary?.refused[reason.value] ?? 0,
  })).filter((reason) => reason.count > 0);
  return (
    <Panel title="Refused requests" note="Turned away by a limit, so they cost nothing.">
      {reasons.length === 0 ? (
        <Unavailable>{summary ? "Nothing was refused." : undefined}</Unavailable>
      ) : (
        <CountList items={reasons} tone="warn" />
      )}
    </Panel>
  );
}
