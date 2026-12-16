import { useState } from "react";
import { Link } from "react-router-dom";
import type { PublicRange } from "../api/public";
import { useAdminKeyState } from "../auth/AdminKeyContext";
import { LiveIndicator } from "../components/LiveIndicator";
import { Legend, LatencyChart, TrafficChart } from "../components/public/Charts";
import { DemoButton } from "../components/public/DemoButton";
import { HowBuiltPanel } from "../components/public/HowBuiltPanel";
import { KpiStrip } from "../components/public/KpiStrip";
import { Panel, Unavailable } from "../components/public/Panel";
import { EventsPanel, ProviderPanel } from "../components/public/ProviderPanel";
import { RefusalsPanel } from "../components/public/RefusalsPanel";
import { RequestsPanel } from "../components/public/RequestsPanel";
import { PUBLIC_POLL_MS, usePublicProviders, usePublicSummary, usePublicTimeseries } from "../hooks/usePublic";

const DIABLO = "https://diablo-raghav.duckdns.org";
const REPO = "https://github.com/Raghavendra1729-cell/llm-gateway";
const RANGES: { value: PublicRange; label: string }[] = [
  { value: "24h", label: "24 hours" },
  { value: "7d", label: "7 days" },
];

function RangeToggle({ value, onChange }: { value: PublicRange; onChange: (value: PublicRange) => void }) {
  return (
    <div role="group" aria-label="Chart range" className="inline-flex rounded-sm border border-rule-strong bg-panel p-0.5">
      {RANGES.map((range) => (
        <button
          key={range.value}
          type="button"
          aria-pressed={value === range.value}
          onClick={() => onChange(range.value)}
          className={`h-7 rounded-[3px] px-3 text-sm font-medium ${value === range.value ? "bg-accent text-on-accent" : "text-ink-2 hover:text-ink"}`}
        >
          {range.label}
        </button>
      ))}
    </div>
  );
}

export function PublicDashboard() {
  const { adminKey } = useAdminKeyState();
  const [range, setRange] = useState<PublicRange>("24h");
  const summary = usePublicSummary();
  const series = usePublicTimeseries(range);
  const providers = usePublicProviders();
  const unavailable = [summary, series, providers].some((q) => q.data === undefined && q.isError);
  const bucket = series.data?.bucket ?? (range === "24h" ? "hour" : "day");
  const unit = bucket === "hour" ? "hour" : "day";

  return (
    <>
      <a href="#main" className="sr-only z-30 rounded-sm bg-panel px-3 py-2 focus:not-sr-only focus:fixed focus:left-3 focus:top-3">
        Skip to content
      </a>
      <header className="border-b border-rule bg-panel">
        <div className="mx-auto flex w-full max-w-[1240px] flex-wrap items-center justify-between gap-x-6 gap-y-3 px-4 py-4 md:px-6">
          <div className="min-w-0">
            <h1 className="text-lg font-semibold">LLM Gateway</h1>
            <p className="max-w-[60ch] text-sm text-ink-2">
              OpenAI-compatible gateway: API keys, rate limits, provider failover, usage records.
            </p>
          </div>
          <div className="flex min-w-0 flex-wrap items-center gap-x-4 gap-y-2">
            <LiveIndicator everySeconds={PUBLIC_POLL_MS / 1000} />
            {summary.data && (
              <span className="rounded-sm bg-off-soft px-2 py-0.5 font-mono text-xs text-ink-2" title={`Build ${summary.data.version}`}>
                {summary.data.version.slice(0, 7)}
              </span>
            )}
            <Link
              to="/admin"
              className="inline-flex h-8 items-center rounded-sm bg-accent px-3 font-medium text-on-accent hover:bg-accent-strong"
            >
              {adminKey === null ? "Log in as admin" : "Admin"}
            </Link>
          </div>
        </div>
      </header>

      <main id="main" tabIndex={-1} className="mx-auto w-full max-w-[1240px] space-y-4 p-4 outline-none md:p-6">
        {unavailable && (
          <p role="status" className="rounded-sm border border-rule bg-warn-soft px-3 py-2 text-sm text-warn">
            Live data is unavailable right now. The page tries again every {PUBLIC_POLL_MS / 1000} seconds.
          </p>
        )}

        <p className="max-w-[75ch] text-ink-2">
          An LLM gateway sits between apps and AI providers. It handles API keys, usage limits, failover and usage records. The{" "}
          <a href={DIABLO} target="_blank" rel="noreferrer" className="text-accent underline underline-offset-2 hover:text-accent-strong">
            Diablo chatbot
          </a>{" "}
          sends all of its traffic through this gateway. This page shows that live traffic, read-only.
        </p>

        <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
          <h2 className="text-md font-semibold">Last 24 hours</h2>
          <DemoButton />
        </div>
        <KpiStrip summary={summary.data} />

        <div className="flex flex-wrap items-center justify-between gap-3 pt-4">
          <h2 className="text-md font-semibold">Traffic and latency</h2>
          <RangeToggle value={range} onChange={setRange} />
        </div>
        <div className="grid gap-4 lg:grid-cols-2">
          <Panel
            title={`Requests per ${unit}`}
            note="How many requests arrived. The red part is the ones that failed."
            actions={<Legend items={[{ label: "Requests", className: "bg-accent" }, { label: "Errors", className: "bg-bad" }]} />}
          >
            <div className="p-4">
              {series.data ? <TrafficChart points={series.data.points} bucket={series.data.bucket} /> : <Unavailable />}
            </div>
          </Panel>
          <Panel
            title="Latency"
            note={`How long answers took, by ${unit}. p50 is a typical request, p95 the slow end.`}
            actions={<Legend items={[{ label: "p50", className: "bg-accent" }, { label: "p95", className: "bg-warn" }]} />}
          >
            <div className="p-4">
              {series.data ? <LatencyChart points={series.data.points} bucket={series.data.bucket} /> : <Unavailable />}
            </div>
          </Panel>
        </div>

        <div className="grid items-start gap-4 lg:grid-cols-[2fr_1fr]">
          <ProviderPanel data={providers.data} />
          <EventsPanel data={providers.data} />
        </div>

        <RefusalsPanel summary={summary.data} />
        <RequestsPanel />
        <HowBuiltPanel />
      </main>

      <footer className="mx-auto w-full max-w-[1240px] px-4 pb-8 pt-2 text-xs text-ink-3 md:px-6">
        Read-only. Prompts and responses are never stored. Keys are shown as a short hash.{" "}
        <a href={REPO} target="_blank" rel="noreferrer" className="text-ink-2 underline underline-offset-2 hover:text-accent">
          Source on GitHub
        </a>
      </footer>
    </>
  );
}
