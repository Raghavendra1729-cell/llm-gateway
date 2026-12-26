import type { PublicSummary } from "../../api/public";
import { formatCompact, formatNumber } from "../../lib/format";

function Kpi({ label, value, sub }: { label: string; value: string; sub: string }) {
  return (
    <div className="bg-panel px-4 py-3">
      <p className="text-sm text-ink-2">{label}</p>
      <p className="text-fig font-semibold">{value}</p>
      <p className="text-xs text-ink-2">{sub}</p>
    </div>
  );
}

export function KpiStrip({ summary }: { summary: PublicSummary }) {
  const w = summary.window;
  return (
    <section aria-label="Totals" className="grid grid-cols-2 gap-px overflow-hidden rounded-md border border-rule bg-rule md:grid-cols-4">
      <Kpi label="Requests" value={formatNumber(w.requests)} sub={`${formatNumber(w.ok)} answered, ${formatNumber(w.errors)} failed`} />
      <Kpi label="Failovers" value={formatNumber(w.failovers)} sub="a provider failed, the next one was asked" />
      <Kpi label="Refused" value={formatNumber(summary.refused_total)} sub="stopped by a limit before any provider" />
      <Kpi
        label="Tokens"
        value={formatCompact(w.prompt_tokens + w.completion_tokens)}
        sub={`${formatCompact(w.prompt_tokens)} read, ${formatCompact(w.completion_tokens)} written`}
      />
    </section>
  );
}
