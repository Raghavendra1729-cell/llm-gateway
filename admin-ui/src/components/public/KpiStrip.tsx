import type { Run } from "../../api/public";
import { formatNumber } from "../../lib/format";
import { totals } from "../../lib/run";

function Kpi({ label, value, sub }: { label: string; value: number; sub: string }) {
  return (
    <div className="bg-panel px-4 py-3">
      <p className="text-sm text-ink-2">{label}</p>
      <p className="text-fig font-semibold">{formatNumber(value)}</p>
      <p className="text-xs text-ink-2">{sub}</p>
    </div>
  );
}

export function KpiStrip({ run }: { run: Run }) {
  const { requests, answered, failed, refused, failovers, read, written } = totals(run);
  return (
    <section aria-label="Totals" className="grid grid-cols-2 gap-px overflow-hidden rounded-md border border-rule bg-rule md:grid-cols-4">
      <Kpi label="Requests" value={requests} sub={`${answered} answered, ${refused} refused, ${failed} failed`} />
      <Kpi label="Failovers" value={failovers} sub="a provider failed, the next one was asked" />
      <Kpi label="Refused" value={refused} sub="stopped by a limit before any provider" />
      <Kpi label="Tokens" value={read + written} sub={`${formatNumber(read)} read, ${formatNumber(written)} written`} />
    </section>
  );
}
