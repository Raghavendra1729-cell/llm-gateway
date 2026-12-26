import type { PublicRequest, PublicSummary } from "../../api/public";
import { formatAdded, formatMs, formatNumber, formatShare } from "../../lib/format";
import { timeShare, type TimeShare } from "../../lib/timing";
import { Legend } from "./Charts";
import { Panel, Unavailable } from "./Panel";

function Pair({ label, median, p95 }: { label: string; median: string; p95: string }) {
  return (
    <div>
      <p className="text-sm text-ink-2">{label}</p>
      <p className="text-fig font-semibold">{median}</p>
      <p className="text-xs text-ink-2">median, 95% under {p95}</p>
    </div>
  );
}

function ShareBar({ time }: { time: TimeShare }) {
  return (
    <div className="min-w-0">
      <p>
        The newest {formatNumber(time.count)} requests took {formatMs(time.totalMs)} added up. The gateway used {formatAdded(time.gatewayMs)} of it,{" "}
        <strong className="font-semibold">{formatShare(time.share)}</strong>. The rest was waiting for a provider.
      </p>
      <div aria-hidden className="mt-3 flex h-4 gap-0.5">
        <span className="min-w-1 rounded-l-xs bg-chart" style={{ width: `${time.share * 100}%` }} />
        <span className="flex-1 rounded-r-xs bg-chart-context" />
      </div>
      <div className="mt-2">
        <Legend items={[{ label: `Gateway ${formatAdded(time.gatewayMs)}`, className: "bg-chart" }, { label: `Providers ${formatMs(time.providerMs)}`, className: "bg-chart-context" }]} />
      </div>
    </div>
  );
}

type Props = { summary: PublicSummary; requests: PublicRequest[] | undefined };

export function TimingPanel({ summary, requests }: Props) {
  const w = summary.window;
  const time = requests && timeShare(requests);
  return (
    <Panel
      title="Where the time goes"
      note="Measured in the gateway from after the key check, in whole milliseconds. The simulated providers wait on purpose, like a real model."
    >
      <div className="grid gap-x-10 gap-y-6 p-4 md:grid-cols-[auto_auto_1fr]">
        <Pair label="Added by the gateway" median={formatAdded(w.gateway_p50_ms)} p95={formatAdded(w.gateway_p95_ms)} />
        <Pair label="Whole request" median={formatMs(w.p50_ms)} p95={formatMs(w.p95_ms)} />
        {time ? <ShareBar time={time} /> : <Unavailable />}
      </div>
    </Panel>
  );
}
