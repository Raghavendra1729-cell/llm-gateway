import type { ReactNode } from "react";
import type { PublicSummary } from "../../api/public";
import { formatCompact, formatMs, formatNumber, formatPercent } from "../../lib/format";

const DASH = "–";

function Kpi({ label, value, sub, help, tone }: { label: string; value: string; sub: ReactNode; help: string; tone?: "warn" }) {
  return (
    <div className="bg-panel px-4 py-3">
      <p className="text-sm text-ink-2">{label}</p>
      <p className={`text-fig font-semibold ${tone === "warn" ? "text-warn" : ""}`}>{value}</p>
      <p className="text-xs text-ink-2">{sub}</p>
      <p className="mt-1 text-xs text-ink-3">{help}</p>
    </div>
  );
}

export function KpiStrip({ summary }: { summary: PublicSummary | undefined }) {
  const w = summary?.window;
  const since = summary?.all_time.first_request_at
    ? ` since ${new Date(summary.all_time.first_request_at).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" })}`
    : "";
  return (
    <section aria-label="Last 24 hours" className="grid grid-cols-2 gap-px overflow-hidden rounded-md border border-rule bg-rule md:grid-cols-3">
      <Kpi
        label="Requests, 24 h"
        help="Calls the gateway handled in the last 24 hours."
        value={w ? formatCompact(w.requests) : DASH}
        sub={summary ? `${formatCompact(summary.all_time.requests)} all time${since}` : " "}
      />
      <Kpi
        label="Success rate"
        help="Share of requests that got an answer."
        value={w ? formatPercent(w.success_rate) : DASH}
        sub={w ? `${formatNumber(w.ok)} ok, ${formatNumber(w.errors)} errors` : " "}
      />
      <Kpi
        label="Latency p50"
        help="p50: half of requests were faster. p95: 95% were faster. First token: time until the answer starts appearing."
        value={w ? formatMs(w.p50_ms) : DASH}
        sub={w ? `p95 ${formatMs(w.p95_ms)}, first token p50 ${formatMs(w.ttft_p50_ms)}` : " "}
      />
      <Kpi
        label="Tokens, 24 h"
        help="Units of text the AI read and wrote."
        value={w ? formatCompact(w.prompt_tokens + w.completion_tokens) : DASH}
        sub={w ? `${formatCompact(w.prompt_tokens)} in, ${formatCompact(w.completion_tokens)} out` : " "}
      />
      <Kpi
        label="Failovers"
        help="When one AI provider fails, the gateway switches to another."
        value={w ? formatNumber(w.failovers) : DASH}
        sub={w ? `across ${formatNumber(w.requests_with_failover)} requests` : " "}
      />
      <Kpi
        label="Refused"
        help="Requests the gateway turned away to protect limits or budget."
        value={summary ? formatNumber(summary.refused_total) : DASH}
        sub="stopped before any provider"
        tone={summary && summary.refused_total > 0 ? "warn" : undefined}
      />
    </section>
  );
}
