import { useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import type { PublicSummary, TimePoint } from "../api/public";
import { useAdminKeyState } from "../auth/AdminKeyContext";
import { LiveIndicator } from "../components/LiveIndicator";
import { Legend, LatencyChart, TrafficChart } from "../components/public/Charts";
import { DemoButton } from "../components/public/DemoButton";
import { KpiStrip } from "../components/public/KpiStrip";
import { ModelsPanel } from "../components/public/ModelsPanel";
import { Panel, Unavailable } from "../components/public/Panel";
import { EventsPanel, ProviderPanel } from "../components/public/ProviderPanel";
import { RefusalsPanel } from "../components/public/RefusalsPanel";
import { RequestsPanel } from "../components/public/RequestsPanel";
import { TryPanel } from "../components/public/TryPanel";
import { PUBLIC_POLL_MS, useDemoProgress, usePublicProviders, usePublicSummary, usePublicTimeseries } from "../hooks/usePublic";

// Rows are written a moment after the answer, so the last numbers are read this long after a run.
const SETTLE_MS = 3_000;
const ROW_WRITTEN_MS = 500;

const DIABLO = "https://diablo-raghav.duckdns.org";
const REPO = "https://github.com/Raghavendra1729-cell/llm-gateway";
const API_DOCS = `${REPO}/blob/main/docs/API.md`;

const headerLink = "text-sm font-medium text-ink-2 underline-offset-2 hover:text-ink hover:underline";
const textLink = "text-accent underline underline-offset-2 hover:text-accent-strong";

function Header() {
  const { adminKey } = useAdminKeyState();
  return (
    <header className="border-b border-rule bg-panel">
      <div className="mx-auto flex w-full max-w-[1240px] flex-wrap items-center justify-between gap-x-6 gap-y-2 px-4 py-3 md:px-6">
        <h1 className="text-lg font-semibold">LLM Gateway</h1>
        <nav aria-label="Links" className="flex flex-wrap items-center gap-x-4 gap-y-2">
          <a href={DIABLO} target="_blank" rel="noreferrer" className={headerLink}>Diablo, the app using it</a>
          <a href={API_DOCS} target="_blank" rel="noreferrer" className={headerLink}>API docs</a>
          <a href={REPO} target="_blank" rel="noreferrer" className={headerLink}>Code on GitHub</a>
          <Link to="/admin" className={headerLink}>{adminKey === null ? "Admin login" : "Admin"}</Link>
        </nav>
      </div>
    </header>
  );
}

function Intro() {
  return (
    <div className="max-w-[75ch] space-y-2">
      <p className="text-md">
        One API in front of several AI providers. It checks the key, applies limits, moves to the next provider when one fails, and
        records what each request used.
      </p>
      <p className="text-ink-2">
        Everything on this page is <strong className="font-semibold text-ink">example traffic</strong> to two simulated providers, sent
        through the real gateway. It costs no AI tokens and is deleted after 30 minutes. My real traffic, from the{" "}
        <a href={DIABLO} target="_blank" rel="noreferrer" className={textLink}>Diablo chatbot</a>, is only visible to me.
      </p>
    </div>
  );
}

function Numbers({ summary, points }: { summary: PublicSummary | undefined; points: TimePoint[] | undefined }) {
  return (
    <div className="space-y-4">
      <KpiStrip summary={summary} />
      <div className="grid gap-4 lg:grid-cols-2">
        <Panel
          title="Requests"
          note="Every 5 seconds"
          actions={<Legend items={[{ label: "All", className: "bg-accent" }, { label: "Failed", className: "bg-bad" }]} />}
        >
          <div className="p-4">{points ? <TrafficChart points={points} /> : <Unavailable />}</div>
        </Panel>
        <Panel
          title="Latency"
          note="Every 5 seconds"
          actions={<Legend items={[{ label: "Median", className: "bg-accent" }, { label: "95% under", className: "bg-warn" }]} />}
        >
          <div className="p-4">{points ? <LatencyChart points={points} /> : <Unavailable />}</div>
        </Panel>
      </div>
    </div>
  );
}

export function PublicDashboard() {
  const client = useQueryClient();
  const [run, setRun] = useState<string | null>(null);
  const [fast, setFast] = useState(false);
  const progress = useDemoProgress(run).data;
  const finished = progress?.finished === true;
  const refresh = useCallback(() => void client.invalidateQueries({ queryKey: ["public"] }), [client]);
  useEffect(() => {
    if (!finished) return;
    const timer = setTimeout(() => {
      refresh();
      setFast(false);
    }, SETTLE_MS);
    return () => clearTimeout(timer);
  }, [finished, refresh]);
  const startRun = (runId: string) => {
    setRun(runId);
    setFast(true);
    refresh();
  };

  const summary = usePublicSummary(fast);
  const series = usePublicTimeseries(fast);
  const providers = usePublicProviders(fast);
  const unavailable = [summary, series, providers].some((q) => q.data === undefined && q.isError);
  const empty = summary.data?.window.requests === 0;

  return (
    <>
      <a href="#main" className="sr-only z-30 rounded-sm bg-panel px-3 py-2 focus:not-sr-only focus:fixed focus:left-3 focus:top-3">
        Skip to content
      </a>
      <Header />
      <main id="main" tabIndex={-1} className="mx-auto w-full max-w-[1240px] space-y-6 p-4 outline-none md:p-6">
        {unavailable && (
          <p role="status" className="rounded-sm border border-rule bg-warn-soft px-3 py-2 text-sm text-warn">
            The numbers cannot be read right now. The page tries again every {PUBLIC_POLL_MS / 1000} seconds.
          </p>
        )}
        <Intro />

        <div className="flex flex-wrap items-center justify-between gap-x-6 gap-y-2">
          <DemoButton onStart={startRun} progress={progress} running={run !== null && !finished} />
          <LiveIndicator />
        </div>
        {empty ? (
          <p className="text-ink-2">No traffic in the last 30 minutes. The button sends 45 requests over 25 seconds and the numbers fill in here.</p>
        ) : (
          <Numbers summary={summary.data} points={series.data?.points} />
        )}

        <TryPanel onSent={() => setTimeout(refresh, ROW_WRITTEN_MS)} />

        {!empty && (
          <>
            <div className="grid items-start gap-4 lg:grid-cols-2">
              <ProviderPanel data={providers.data} />
              <EventsPanel data={providers.data} />
              <RefusalsPanel summary={summary.data} />
              <ModelsPanel summary={summary.data} />
            </div>
            <RequestsPanel fast={fast} />
          </>
        )}
      </main>
    </>
  );
}
