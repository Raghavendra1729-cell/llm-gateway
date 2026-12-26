import { useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useState } from "react";
import type { PublicProviders, PublicRequest, PublicSummary, TimePoint } from "../api/public";
import { LiveIndicator } from "../components/LiveIndicator";
import { SkipLink } from "../components/SkipLink";
import { ChartTable, FAILED_MARK, LatencyChart, Legend, TrafficChart } from "../components/public/Charts";
import { DemoButton } from "../components/public/DemoButton";
import { KpiStrip } from "../components/public/KpiStrip";
import { LimitsPanel } from "../components/public/LimitsPanel";
import { ModelsPanel } from "../components/public/ModelsPanel";
import { Panel, Unavailable } from "../components/public/Panel";
import { ProviderPanel } from "../components/public/ProviderPanel";
import { PublicFooter } from "../components/public/PublicFooter";
import { PublicHeader } from "../components/public/PublicHeader";
import { RequestsPanel } from "../components/public/RequestsPanel";
import { Section } from "../components/public/Section";
import { SpeedPanel } from "../components/public/SpeedPanel";
import { TryPanel } from "../components/public/TryPanel";
import { PUBLIC_POLL_MS, useDemoProgress, usePublicProviders, usePublicRequests, usePublicSummary, usePublicTimeseries } from "../hooks/usePublic";
import { DIABLO_URL } from "../lib/links";

// Rows are written a moment after the answer, so the last numbers are read this long after a run.
const SETTLE_MS = 3_000;
const ROW_WRITTEN_MS = 500;

function Intro() {
  return (
    <div className="space-y-4 pt-4 md:pt-8">
      <h1 className="max-w-[18ch] text-display font-extrabold text-balance">Every AI call my apps make goes through here.</h1>
      <p className="max-w-[62ch] text-lead text-ink-2">
        One OpenAI-style API in front of several AI providers. It checks the key, applies limits, moves to the next provider when one fails,
        and records what each request used. My chat agent{" "}
        <a href={DIABLO_URL} className="text-accent underline underline-offset-4 hover:text-accent-strong">Diablo</a> runs on it.
      </p>
      <p className="max-w-[75ch] border-l-4 border-accent pl-3 text-ink-2">
        This page shows only <strong className="font-semibold text-ink">example traffic</strong> to two simulated providers, sent through the
        real gateway. It costs no AI tokens and is deleted after 30 minutes. My real traffic is only visible to me.
      </p>
    </div>
  );
}

type NumbersProps = {
  summary: PublicSummary;
  points: TimePoint[] | undefined;
  requests: PublicRequest[] | undefined;
  providers: PublicProviders | undefined;
};

function Numbers({ summary, points, requests, providers }: NumbersProps) {
  return (
    <>
      <SpeedPanel summary={summary} requests={requests} />
      <KpiStrip summary={summary} />
      <div className="grid gap-4 lg:grid-cols-2">
        <Panel
          title="Requests over time"
          note="Every 5 seconds"
          actions={<Legend items={[{ label: "Answered", className: "bg-chart" }, { label: "Failed", className: "bg-bad", mark: FAILED_MARK }]} />}
        >
          <div className="p-4">{points ? <TrafficChart points={points} /> : <Unavailable />}</div>
        </Panel>
        <Panel
          title="Latency over time"
          note="Every 5 seconds"
          actions={<Legend items={[{ label: "Median", className: "bg-chart" }, { label: "95% under (dashed)", className: "bg-chart-context" }]} />}
        >
          <div className="p-4">{points ? <LatencyChart points={points} /> : <Unavailable />}</div>
        </Panel>
      </div>
      {points && <ChartTable points={points} />}
      <div className="grid items-start gap-4 lg:grid-cols-2">
        <ProviderPanel data={providers} />
        <ModelsPanel summary={summary} />
      </div>
    </>
  );
}

const Note = ({ children }: { children: string }) => (
  <p className="rounded-md border border-dashed border-rule-strong px-4 py-8 text-center text-ink-2">{children}</p>
);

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
  const requests = usePublicRequests(fast);
  const unavailable = [summary, series, providers].some((q) => q.data === undefined && q.isError);
  const running = run !== null && !finished;
  const hasNumbers = summary.data !== undefined && summary.data.window.requests > 0;

  function placeholder() {
    if (running) return "The first requests are on their way.";
    if (summary.data) return "No traffic in the last 30 minutes. Run example traffic to send 45 requests over 25 seconds and see how little time the gateway adds.";
    return summary.isError ? "No numbers to show yet." : "Loading the numbers.";
  }

  return (
    <>
      <SkipLink />
      <PublicHeader />
      <main id="main" tabIndex={-1} className="mx-auto w-full max-w-[1240px] space-y-12 px-4 py-6 outline-none md:space-y-16 md:px-6 md:pb-16">
        <Intro />
        <TryPanel onSent={() => setTimeout(refresh, ROW_WRITTEN_MS)} />
        <Section
          title="Example traffic"
          note="Four made-up apps send 45 requests. Some of them hit a failing provider and some go over a limit."
          actions={hasNumbers && <LiveIndicator />}
        >
          <DemoButton onStart={startRun} progress={progress} running={running} />
          {unavailable && (
            <p role="status" className="rounded-sm border border-rule bg-warn-soft px-3 py-2 text-sm text-warn">
              The numbers cannot be read right now. The page tries again every {PUBLIC_POLL_MS / 1000} seconds.
            </p>
          )}
          {summary.data && hasNumbers ? (
            <Numbers summary={summary.data} points={series.data?.points} requests={requests.data?.data} providers={providers.data} />
          ) : (
            <Note>{placeholder()}</Note>
          )}
          {hasNumbers && <RequestsPanel fast={fast} />}
        </Section>
        <LimitsPanel summary={summary.data} />
      </main>
      <PublicFooter />
    </>
  );
}
