import { useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import type { PublicRange } from "../api/public";
import { useAdminKeyState } from "../auth/AdminKeyContext";
import { LiveIndicator } from "../components/LiveIndicator";
import { Legend, LatencyChart, TrafficChart } from "../components/public/Charts";
import { DemoButton } from "../components/public/DemoButton";
import { KpiStrip } from "../components/public/KpiStrip";
import { Panel, Unavailable } from "../components/public/Panel";
import { EventsPanel, ProviderPanel } from "../components/public/ProviderPanel";
import { Tour, markTourDone, tourDone } from "../components/public/Tour";
import { TokensPanel } from "../components/public/TokensPanel";
import { RefusalsPanel } from "../components/public/RefusalsPanel";
import { RequestsPanel } from "../components/public/RequestsPanel";
import {
  PUBLIC_POLL_MS,
  useDemoProgress,
  usePublicProviders,
  usePublicSummary,
  usePublicTimeseries,
} from "../hooks/usePublic";

// After a run ends, keep polling fast this long so the last rows are written and shown.
const SETTLE_MS = 3_000;

const DIABLO = "https://diablo-raghav.duckdns.org";
const REPO = "https://github.com/Raghavendra1729-cell/llm-gateway";
const RANGES: { value: PublicRange; label: string }[] = [
  { value: "24h", label: "24 hours" },
  { value: "7d", label: "7 days" },
];

function Segmented<T extends string>({ label, options, value, onChange }: {
  label: string;
  options: { value: T; label: string }[];
  value: T;
  onChange: (value: T) => void;
}) {
  return (
    <div role="group" aria-label={label} className="inline-flex rounded-sm border border-rule-strong bg-panel p-0.5">
      {options.map((option) => (
        <button
          key={option.value}
          type="button"
          aria-pressed={value === option.value}
          onClick={() => onChange(option.value)}
          className={`h-7 rounded-[3px] px-3 text-sm font-medium ${value === option.value ? "bg-accent text-on-accent" : "text-ink-2 hover:text-ink"}`}
        >
          {option.label}
        </button>
      ))}
    </div>
  );
}

export function PublicDashboard() {
  const { adminKey } = useAdminKeyState();
  const [range, setRange] = useState<PublicRange>("24h");
  const [tourOpen, setTourOpen] = useState(() => !tourDone());
  const closeTour = useCallback(() => {
    markTourDone();
    setTourOpen(false);
  }, []);
  const client = useQueryClient();
  const [run, setRun] = useState<string | null>(null);
  const [fast, setFast] = useState(false);
  const progress = useDemoProgress(run).data;
  const finished = progress?.finished === true;
  useEffect(() => {
    if (!finished) return;
    const timer = setTimeout(() => {
      void client.invalidateQueries({ queryKey: ["public"] });
      setFast(false);
    }, SETTLE_MS);
    return () => clearTimeout(timer);
  }, [finished, client]);
  const startRun = (runId: string) => {
    setRun(runId);
    setFast(true);
    void client.invalidateQueries({ queryKey: ["public"] });
  };
  const summary = usePublicSummary(fast);
  const series = usePublicTimeseries(range, fast);
  const providers = usePublicProviders(fast);
  const unavailable = [summary, series, providers].some((q) => q.data === undefined && q.isError);
  const empty = summary.data?.window.requests === 0;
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
            <a href={REPO} target="_blank" rel="noreferrer" className="text-sm font-medium text-ink-2 underline-offset-2 hover:text-ink hover:underline">
              Code on GitHub
            </a>
            <button
              type="button"
              onClick={() => setTourOpen(true)}
              className="text-sm font-medium text-ink-2 underline-offset-2 hover:text-ink hover:underline"
            >
              Take the tour
            </button>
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

        <div id="tour-intro" className="space-y-3">
          <p className="rounded-sm bg-accent-soft px-3 py-2 text-sm text-ink">Example data: real metrics are admin-only.</p>
          <p className="max-w-[75ch] text-ink-2">
            An LLM gateway sits between apps and AI providers and handles API keys, usage limits, failover and usage records. This
            public page is a live example: the button below sends requests through the real gateway to a simulated provider. My real
            traffic, from the{" "}
            <a href={DIABLO} target="_blank" rel="noreferrer" className="text-accent underline underline-offset-2 hover:text-accent-strong">
              Diablo chatbot
            </a>
            , is only visible to the admin.
          </p>
        </div>

        <div
          id="tour-demo"
          className={empty ? "rounded-md border border-dashed border-rule-strong bg-panel p-4" : ""}
        >
          {empty && (
            <p className="mb-3 text-ink-2">
              No example traffic yet. Press Run example traffic to send ~45 requests through the gateway to a simulated provider.
            </p>
          )}
          <DemoButton onStart={startRun} progress={progress} running={run !== null && !finished} />
        </div>

        {!empty && (
          <>
            <h2 className="pt-2 text-md font-semibold">Last 24 hours</h2>
            <div id="tour-kpis" className="space-y-4">
              <KpiStrip summary={summary.data} />
              <TokensPanel summary={summary.data} series={series.data} />
            </div>

            <div className="flex flex-wrap items-center justify-between gap-3 pt-4">
              <h2 className="text-md font-semibold">Traffic and latency</h2>
              <Segmented label="Chart range" options={RANGES} value={range} onChange={setRange} />
            </div>
            <div id="tour-health" className="space-y-4">
              <div className="grid gap-4 lg:grid-cols-2">
                <Panel
                  title={`Requests per ${unit}`}
                  note="Requests arriving per time slot. Red is failures."
                  actions={<Legend items={[{ label: "Requests", className: "bg-accent" }, { label: "Errors", className: "bg-bad" }]} />}
                >
                  <div className="p-4">
                    {series.data ? <TrafficChart points={series.data.points} bucket={series.data.bucket} /> : <Unavailable />}
                  </div>
                </Panel>
                <Panel
                  title="Latency"
                  note="p50 is a typical request, p95 the slow end."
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
            </div>

            <RefusalsPanel summary={summary.data} />
            <div id="tour-requests">
              <RequestsPanel fast={fast} />
            </div>
          </>
        )}
      </main>

      <footer className="mx-auto w-full max-w-[1240px] px-4 pb-8 pt-2 text-xs text-ink-3 md:px-6">
        Read-only example data. Real traffic is visible only to the admin. Prompts and responses are never stored.
      </footer>
      {tourOpen && <Tour onClose={closeTour} />}
    </>
  );
}
