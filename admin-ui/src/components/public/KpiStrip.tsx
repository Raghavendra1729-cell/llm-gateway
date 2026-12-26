import type { PublicSummary } from "../../api/public";
import { formatCompact, formatMs, formatNumber } from "../../lib/format";

const DASH = "–";

// gateway_ms is stored in whole milliseconds, so 0 means under one.
const formatAdded = (value: number | null) => (value === 0 ? "< 1 ms" : formatMs(value));

function Kpi({ label, value, sub }: { label: string; value: string; sub: string }) {
  return (
    <div className="bg-panel px-4 py-3">
      <p className="text-sm text-ink-2">{label}</p>
      <p className="text-fig font-semibold">{value}</p>
      <p className="text-xs text-ink-2">{sub}</p>
    </div>
  );
}

export function KpiStrip({ summary }: { summary: PublicSummary | undefined }) {
  const w = summary?.window;
  return (
    <section aria-label="Totals" className="grid grid-cols-2 gap-px overflow-hidden rounded-md border border-rule bg-rule md:grid-cols-3">
      <Kpi label="Requests" value={w ? formatNumber(w.requests) : DASH} sub={w ? `${formatNumber(w.ok)} answered, ${formatNumber(w.errors)} failed` : " "} />
      <Kpi label="Median latency" value={w ? formatMs(w.p50_ms) : DASH} sub={w ? `95% under ${formatMs(w.p95_ms)}` : " "} />
      <Kpi
        label="Added by the gateway"
        value={w ? formatAdded(w.gateway_p50_ms) : DASH}
        sub={w ? `median, 95% under ${formatAdded(w.gateway_p95_ms)}` : " "}
      />
      <Kpi label="Failovers" value={w ? formatNumber(w.failovers) : DASH} sub="a provider failed, the next one was asked" />
      <Kpi label="Refused" value={summary ? formatNumber(summary.refused_total) : DASH} sub="stopped by a limit before any provider" />
      <Kpi
        label="Tokens"
        value={w ? formatCompact(w.prompt_tokens + w.completion_tokens) : DASH}
        sub={w ? `${formatCompact(w.prompt_tokens)} read, ${formatCompact(w.completion_tokens)} written` : " "}
      />
    </section>
  );
}
