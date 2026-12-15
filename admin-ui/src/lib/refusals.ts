import { readable } from "./format";

export type RefusalReason = { value: string; label: string };

// The backend owns these names.
export const REFUSAL_REASONS: RefusalReason[] = [
  { value: "rate_limited", label: "Rate limited" },
  { value: "user_rate_limited", label: "User rate limited" },
  { value: "budget_exceeded", label: "Over daily budget" },
  { value: "limiter_unavailable", label: "Limiter unavailable" },
  { value: "usage_backlog_full", label: "Usage backlog full" },
];

const byValue = new Map(REFUSAL_REASONS.map((entry) => [entry.value, entry]));

export function refusalReason(value: string): RefusalReason {
  return byValue.get(value) ?? { value, label: readable(value) };
}

export const totalRefused = (counts: Partial<Record<string, number>> | undefined) =>
  Object.values(counts ?? {}).reduce<number>((sum, count) => sum + (count ?? 0), 0);
