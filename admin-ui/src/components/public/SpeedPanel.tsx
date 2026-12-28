import type { Run } from "../../api/public";
import { formatAdded, formatCount, formatMs, formatNumber } from "../../lib/format";
import { percentile, timeSplit } from "../../lib/timing";
import { Panel } from "./Panel";
import { SplitBar } from "./SplitBar";

// With fewer requests the slowest one alone would decide the 95% value.
const ENOUGH_FOR_P95 = 20;

// Whole milliseconds are rounded down, so 0 means under one.
const atMost = (value: number | null) => (value === 0 ? "under 1 ms" : `at most ${formatMs(value)}`);

export function SpeedPanel({ requests }: Pick<Run, "requests">) {
  const split = timeSplit(requests);
  const p95 = (field: "gateway_ms" | "total_ms") => atMost(percentile(requests.map((r) => r[field]), 0.95));
  const note =
    requests.length === 0 ? "Waiting for the first answers." : `Median of the ${formatCount(requests.length, "request")} that reached a simulated provider.`;
  return (
    <Panel title="What the gateway adds to a request" note={note}>
      <div className="grid gap-x-12 gap-y-6 p-4 md:p-6 lg:grid-cols-[3fr_2fr]">
        <div className="space-y-4">
          <div className="flex flex-wrap items-end gap-x-12 gap-y-4">
            <p>
              <span className={`block text-display font-extrabold ${split ? "text-accent" : "text-rule-strong"}`}>
                {formatAdded(split?.gatewayMedian ?? null)}
              </span>
              <span className="text-md font-medium">added by the gateway</span>
            </p>
            <p>
              <span className={`block text-xl font-bold ${split ? "" : "text-rule-strong"}`}>{formatMs(split?.providerMedian ?? null)}</span>
              <span className="text-md text-ink-2">waiting for the provider</span>
            </p>
          </div>
          {split ? <SplitBar share={split.share} /> : <div className="h-10" />}
        </div>
        <div className="space-y-2 text-ink-2">
          <p className="text-md text-ink">
            Every call pays the gateway's time on top, while the provider's time would be there without it. So the first number has to stay small.
          </p>
          <p className="text-sm">The clock starts after the key check and counts whole milliseconds.</p>
          {/* Keeps its place while a run starts, so nothing below it moves. */}
          <p className={`text-sm ${requests.length < ENOUGH_FOR_P95 ? "invisible" : ""}`}>
            95% of the {formatNumber(requests.length)} requests spent {p95("gateway_ms")} in the gateway and {p95("total_ms")} in total.
          </p>
        </div>
      </div>
    </Panel>
  );
}
