import type { KeyLimits, PublicSummary } from "../../api/public";
import { formatNumber } from "../../lib/format";
import { REFUSAL_REASONS } from "../../lib/refusals";
import { Code } from "./Code";
import { Section } from "./Section";

const LIMITS: { field: keyof KeyLimits; name: string; scope: string; code: string; wait: string }[] = [
  { field: "rpm", name: "Requests per minute", scope: "Each key", code: "rate_limit_exceeded", wait: "Over it, the key waits until the next request fits." },
  { field: "user_rpm", name: "Requests per minute, per user", scope: "Each user inside a key", code: "user_rate_limit_exceeded", wait: "Over it, only that user waits and the others go on." },
  { field: "tpm", name: "Tokens per minute", scope: "Each key", code: "rate_limit_exceeded", wait: "The prompt and max_tokens are reserved first, and the unused part comes back after the answer." },
  { field: "daily_tokens", name: "Tokens per day", scope: "Each key", code: "budget_exceeded", wait: "Over it, the key waits until 00:00 UTC." },
];

const UNDER = `HTTP 200
x-ratelimit-remaining-requests: <requests left>
x-ratelimit-remaining-tokens: <tokens left>`;

const OVER = `HTTP 429
retry-after: <seconds to wait>

{
  "error": {
    "message": "request rate limit reached for this key",
    "type": "rate_limit",
    "code": "rate_limit_exceeded"
  }
}`;

const limitText = (value: number | null) => (value === null ? "No limit" : formatNumber(value));

function Refused({ summary }: { summary: PublicSummary }) {
  const reasons = REFUSAL_REASONS.map(({ value, label }) => ({ label, count: summary.refused[value] ?? 0 })).filter(({ count }) => count > 0);
  if (reasons.length === 0) return null;
  return (
    <p className="border-t border-rule px-4 py-3 text-sm md:px-6">
      Refused in the example traffic: {reasons.map(({ label, count }) => `${label.toLowerCase()} ${formatNumber(count)}`).join(", ")}.
    </p>
  );
}

export function LimitsPanel({ summary }: { summary: PublicSummary | undefined }) {
  const limits = summary?.limits;
  const tries = summary?.try_limits;
  return (
    <Section title="Limits" note="My apps share one small AI credit, so the gateway decides who may spend it. A refused request reaches no provider and costs nothing.">
      <div className="rounded-md border border-rule bg-panel">
        <div className="grid gap-x-10 gap-y-6 p-4 md:p-6 lg:grid-cols-2">
          <div className="space-y-4">
            <dl className="divide-y divide-rule">
              {LIMITS.map((limit) => (
                <div key={limit.name} className="py-3 first:pt-0 last:pb-0">
                  <dt className="flex items-baseline justify-between gap-4 font-semibold">
                    {limit.name}
                    {limits && <span>{limitText(limits[limit.field])}</span>}
                  </dt>
                  <dd className="text-sm text-ink-2">
                    {limit.scope}. {limit.wait}
                  </dd>
                  <dd className="font-mono text-xs text-ink-2 [overflow-wrap:anywhere]">429 {limit.code}</dd>
                </div>
              ))}
            </dl>
            {limits && <p className="text-sm text-ink-2">The numbers are the limits of the example key behind this page.</p>}
            {tries && (
              <p className="text-sm text-ink-2">
                The requests you send from this page have their own limit: {formatNumber(tries.per_address_rpm)} a minute from one address and{" "}
                {formatNumber(tries.all_visitors_rpm)} from all visitors together.
              </p>
            )}
          </div>
          <div className="space-y-4">
            <Code label="With room left, the answer says how much">{UNDER}</Code>
            <Code label="Over a limit, the caller learns when to come back">{OVER}</Code>
          </div>
        </div>
        {summary && <Refused summary={summary} />}
      </div>
    </Section>
  );
}
