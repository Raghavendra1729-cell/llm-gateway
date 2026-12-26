import type { PublicRequest, PublicSummary } from "../../api/public";
import { formatAdded, formatMs, formatNumber, formatShare } from "../../lib/format";
import { LOAD_TESTS_URL } from "../../lib/links";
import { timeSplit, type TimeSplit } from "../../lib/timing";
import { Legend } from "./Charts";
import { Panel, Unavailable } from "./Panel";

// With fewer requests the slowest one alone would decide the 95% value.
const ENOUGH_FOR_P95 = 20;

const sample = (count: number) =>
  count === 1 ? "The newest example request." : `Median of the newest ${formatNumber(count)} example requests.`;

function Split({ split }: { split: TimeSplit }) {
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end gap-x-12 gap-y-4">
        <p>
          <span className="block text-display font-extrabold text-accent">{formatAdded(split.gatewayMedian)}</span>
          <span className="text-md font-medium">added by the gateway</span>
        </p>
        <p>
          <span className="block text-xl font-bold">{formatMs(split.providerMedian)}</span>
          <span className="text-md text-ink-2">waiting for the provider</span>
        </p>
      </div>
      <div>
        <div aria-hidden className="flex h-4 gap-0.5">
          <span className="min-w-1 rounded-l-xs bg-chart" style={{ width: `${split.share * 100}%` }} />
          <span className="flex-1 rounded-r-xs bg-chart-context" />
        </div>
        <div className="mt-2">
          <Legend
            items={[
              { label: `Gateway ${formatShare(split.share)} of the time`, className: "bg-chart" },
              { label: "Providers, the rest", className: "bg-chart-context" },
            ]}
          />
        </div>
      </div>
    </div>
  );
}

type Props = { summary: PublicSummary; requests: PublicRequest[] | undefined };

export function SpeedPanel({ summary, requests }: Props) {
  const w = summary.window;
  const split = requests && timeSplit(requests);
  return (
    <Panel
      title="What the gateway adds to a request"
      note={`${split ? `${sample(split.count)} ` : ""}Measured on example traffic with simulated providers.`}
    >
      <div className="grid gap-x-12 gap-y-6 p-4 md:p-6 lg:grid-cols-[3fr_2fr]">
        {split ? <Split split={split} /> : <Unavailable />}
        <div className="space-y-2 text-ink-2">
          <p className="text-md text-ink">
            Every call pays the gateway's time on top, while the provider's time would be there without it. So the first number has to stay small.
          </p>
          {w.requests >= ENOUGH_FOR_P95 && (
            <p className="text-sm">
              95% of the {formatNumber(w.requests)} example requests: under {formatAdded(w.gateway_p95_ms)} in the gateway, under{" "}
              {formatMs(w.p95_ms)} in total.
            </p>
          )}
          <p className="text-sm">The clock starts after the key check and counts whole milliseconds.</p>
          <p className="text-sm">
            How it holds up with many requests at once is in the{" "}
            <a href={LOAD_TESTS_URL} className="text-accent underline underline-offset-4 hover:text-accent-strong">load tests</a>.
          </p>
        </div>
      </div>
    </Panel>
  );
}
