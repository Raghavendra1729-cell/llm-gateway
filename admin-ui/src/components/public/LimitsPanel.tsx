import type { PublicSummary } from "../../api/public";
import { formatNumber } from "../../lib/format";
import { REFUSAL_REASONS } from "../../lib/refusals";
import { Code } from "./Code";
import { Section } from "./Section";

const LIMITS = [
  { name: "Requests per minute", scope: "Each key", code: "rate_limit_exceeded", wait: "Until the next request fits." },
  { name: "Requests per minute, per user", scope: "Each user inside a key", code: "user_rate_limit_exceeded", wait: "Only that user waits, the others go on." },
  { name: "Tokens per minute", scope: "Each key", code: "rate_limit_exceeded", wait: "The prompt and max_tokens are reserved first, the unused part comes back." },
  { name: "Tokens per day", scope: "Each key", code: "budget_exceeded", wait: "Until 00:00 UTC." },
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
  return (
    <Section title="Limits" note="My apps share one small AI credit, so the gateway decides who may spend it. A refused request reaches no provider and costs nothing.">
      <div className="rounded-md border border-rule bg-panel">
        <div className="grid gap-x-10 gap-y-6 p-4 md:p-6 lg:grid-cols-2">
          <dl className="divide-y divide-rule">
            {LIMITS.map((limit) => (
              <div key={limit.name} className="py-3 first:pt-0 last:pb-0">
                <dt className="font-semibold">{limit.name}</dt>
                <dd className="text-sm text-ink-2">
                  {limit.scope}. {limit.wait}
                </dd>
                <dd className="font-mono text-xs text-ink-2 [overflow-wrap:anywhere]">429 {limit.code}</dd>
              </div>
            ))}
          </dl>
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
