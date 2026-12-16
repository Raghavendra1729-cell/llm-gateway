import { useMemo } from "react";
import { Link } from "react-router-dom";
import type { Provider, Summary } from "../api/types";
import { useNow } from "../hooks/useNow";
import { formatMs, formatNumber, formatTime, relativeTime } from "../lib/format";
import { SLOTS, buildLanes, type Lane } from "../lib/lanes";
import { providerStatus, type Tone } from "../lib/providerStatus";
import { Chip } from "./StatusChip";

const STRIP_HEIGHT = 28;
const STRIP_WIDTH = SLOTS * 4 - 1;

const rowGrid =
  "grid min-h-12 grid-cols-[4px_1fr_auto_auto] items-center gap-x-3 gap-y-1 py-2 pr-3 md:h-12 md:grid-cols-[4px_10ch_16ch_1fr_240px_6ch] md:gap-x-4 md:py-0";

const barTone: Record<Tone, string> = { ok: "bg-ok", warn: "bg-warn", bad: "bg-bad", off: "bg-off" };
const barFill: Record<Lane["kind"], string> = { provider: "fill-accent", none: "fill-off", refused: "fill-warn" };

type Props = {
  providers: Provider[] | undefined;
  summary: Summary | undefined;
  providersFailed?: boolean;
  summaryFailed?: boolean;
};

function Strip({ lane, max, loaded, failed }: { lane: Lane; max: number; loaded: boolean; failed: boolean }) {
  const label = !loaded
    ? failed
      ? "Requests unavailable"
      : "Loading requests"
    : lane.total === 0 || lane.lastAt === null
      ? "No requests in the last 60 minutes"
      : `${formatNumber(lane.total)} requests in the last 60 minutes, last at ${formatTime(lane.lastAt)}`;
  return (
    <svg
      role="img"
      aria-label={label}
      viewBox={`0 0 ${STRIP_WIDTH} ${STRIP_HEIGHT}`}
      preserveAspectRatio="none"
      className="col-span-full row-start-3 h-7 w-full md:col-span-1 md:col-start-5 md:row-start-auto md:w-[240px]"
    >
      {lane.counts.map((count, index) =>
        count === 0 ? (
          <rect key={index} x={index * 4} y={STRIP_HEIGHT - 1} width={3} height={1} className="fill-rule-strong" />
        ) : (
          <rect
            key={index}
            x={index * 4}
            y={STRIP_HEIGHT - Math.max(2, (count / max) * STRIP_HEIGHT)}
            width={3}
            height={Math.max(2, (count / max) * STRIP_HEIGHT)}
            className={barFill[lane.kind]}
          />
        ),
      )}
    </svg>
  );
}

type RowProps = { lane: Lane; provider?: Provider; max: number; loaded: boolean; failed: boolean; now: number };

function LaneRow({ lane, provider, max, loaded, failed, now }: RowProps) {
  const status = provider
    ? providerStatus(provider, now)
    : lane.kind === "refused"
      ? { label: "Refused", tone: "warn" as const, dot: "filled" as const, detail: "Turned away by the gateway's limits" }
      : { label: "Unserved", tone: "off" as const, dot: "ring" as const, detail: "Requests no provider could serve" };
  const detail = provider
    ? provider.health_check
      ? [
          status.detail,
          provider.last_latency_ms === null ? "" : `ping ${formatMs(provider.last_latency_ms)}`,
          provider.last_seen ? `last success ${relativeTime(provider.last_seen, now)}` : "",
        ].filter(Boolean).join(", ")
      : status.detail
    : status.detail;
  const since = provider?.since ? `In this state since ${formatTime(provider.since, now)}` : undefined;
  const content = (
    <>
      <span
        aria-hidden
        className={`row-span-2 h-full self-stretch md:row-span-1 ${barTone[status.tone]}`}
      />
      <span className="min-w-0 truncate font-semibold" title={lane.name}>{lane.name}</span>
      <span className="md:col-start-3"><Chip tone={status.tone} dot={status.dot} label={status.label} /></span>
      <span className="min-w-0 truncate text-sm text-ink-2 max-md:col-span-2 max-md:col-start-2 max-md:row-start-2 md:col-start-4" title={since}>
        {detail}
      </span>
      <Strip lane={lane} max={max} loaded={loaded} failed={failed} />
      <span aria-hidden className="text-right font-medium max-md:col-start-4 max-md:row-start-1 md:col-start-6">
        {loaded ? formatNumber(lane.total) : "–"}
      </span>
    </>
  );
  return provider ? (
    <Link
      to={`/admin/providers#${encodeURIComponent(provider.name)}`}
      aria-label={`${lane.name}, ${status.label}${loaded ? `, ${formatNumber(lane.total)} requests in the last hour` : ""}, open provider details`}
      className={`${rowGrid} hover:bg-bg`}
    >
      {content}
    </Link>
  ) : (
    <div className={rowGrid}>{content}</div>
  );
}

function TimeAxis() {
  return (
    <div aria-hidden className="grid grid-cols-[4px_1fr] gap-x-3 py-1 pr-3 text-xs text-ink-3 md:grid-cols-[4px_10ch_16ch_1fr_240px_6ch] md:gap-x-4">
      <span className="col-span-full flex justify-between md:col-span-1 md:col-start-5 md:w-[240px]">
        <span>60 min ago</span>
        <span>30</span>
        <span>now</span>
      </span>
    </div>
  );
}

function LoadingRow() {
  return (
    <div aria-hidden className={rowGrid}>
      <span className="row-span-2 h-full md:row-span-1" />
      <span className="h-3 w-16 rounded-sm bg-bg" />
      <span className="h-5 w-20 rounded-sm bg-bg md:col-start-3" />
      <span className="max-md:col-span-full md:col-start-5 md:w-[240px]">
        <span className="block h-7 border-b border-dashed border-rule-strong" />
      </span>
    </div>
  );
}

export function ProviderLanes({ providers, summary, providersFailed = false, summaryFailed = false }: Props) {
  const now = useNow();
  const minuteStart = Math.floor(now / 60_000) * 60_000;
  const { lanes, max } = useMemo(
    () => buildLanes(summary?.per_minute ?? [], summary?.refused_per_minute ?? [], providers?.map((provider) => provider.name) ?? [], minuteStart),
    [summary, providers, minuteStart],
  );
  const byName = new Map(providers?.map((provider) => [provider.name, provider]));
  return (
    <section>
      <div className="mb-2 flex items-baseline justify-between gap-4">
        <h2 className="text-md font-semibold">Providers</h2>
        <p className="text-xs text-ink-3">Requests per minute, last 60 minutes{max > 0 ? `, tallest bar ${formatNumber(max)}` : ""}</p>
      </div>
      <div className="divide-y divide-rule overflow-hidden rounded-md border border-rule bg-panel">
        {providers === undefined ? (
          providersFailed ? (
            <p className="px-3 py-4 text-ink-2">Provider state could not be loaded.</p>
          ) : (
            [0, 1, 2, 3].map((row) => <LoadingRow key={row} />)
          )
        ) : lanes.length === 0 ? (
          <p className="px-3 py-4 text-ink-2">No providers configured.</p>
        ) : (
          <>
            {lanes.map((lane) => (
              <LaneRow key={lane.name} lane={lane} provider={byName.get(lane.name)} max={max} loaded={summary !== undefined} failed={summaryFailed} now={now} />
            ))}
            <TimeAxis />
          </>
        )}
      </div>
    </section>
  );
}
