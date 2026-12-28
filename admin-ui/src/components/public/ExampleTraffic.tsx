import type { PublicPage, Run } from "../../api/public";
import { POLL_S } from "../../hooks/usePublicPage";
import { SLOT_S } from "../../lib/run";
import { ChartTable, LATENCY_LEGEND, LatencyChart, Legend, TRAFFIC_LEGEND, TrafficChart } from "./Charts";
import { DemoButton } from "./DemoButton";
import { KpiStrip } from "./KpiStrip";
import { ModelsPanel } from "./ModelsPanel";
import { Panel } from "./Panel";
import { ProviderPanel } from "./ProviderPanel";
import { RequestsPanel } from "./RequestsPanel";
import { Section } from "./Section";
import { SpeedPanel } from "./SpeedPanel";

function RunPanels({ page, run }: { page: PublicPage; run: Run }) {
  return (
    <>
      <SpeedPanel requests={run.requests} />
      <KpiStrip run={run} />
      <div className="grid gap-4 lg:grid-cols-2">
        <Panel title="Requests over time" note={`Every ${SLOT_S} seconds of the run`} actions={<Legend items={TRAFFIC_LEGEND} />}>
          <div className="p-4"><TrafficChart run={run} /></div>
        </Panel>
        <Panel title="Time per request" note="Each mark is one request" actions={<Legend items={LATENCY_LEGEND} />}>
          <div className="p-4"><LatencyChart run={run} /></div>
        </Panel>
      </div>
      <ChartTable run={run} />
      <div className="grid items-start gap-4 lg:grid-cols-2">
        <ProviderPanel page={page} run={run} />
        <ModelsPanel run={run} />
      </div>
      <RequestsPanel run={run} />
    </>
  );
}

const Note = ({ children }: { children: string }) => (
  <p className="rounded-md border border-dashed border-rule-strong px-4 py-8 text-center text-ink-2">{children}</p>
);

function empty(page: PublicPage | undefined): string {
  if (!page) return "Loading the last run.";
  if (!page.limits) return "The example traffic is switched off on this gateway.";
  return "There is no run yet. Press the button, and this part of the page fills up while the 45 requests are answered.";
}

export function ExampleTraffic({ page, failing }: { page: PublicPage | undefined; failing: boolean }) {
  const run = page?.run ?? null;
  return (
    <Section
      title="Example traffic"
      note="Four made-up apps send 45 requests through this gateway to two simulated providers, which costs no AI tokens. Some of them meet a failing provider or go over a limit. My real traffic is not on this page."
    >
      {page?.limits && <DemoButton run={run} now={page.generated_at} />}
      {failing && (
        <p role="status" className="rounded-sm border border-rule bg-warn-soft px-3 py-2 text-sm text-warn">
          The numbers cannot be read right now. The page tries again every {POLL_S} seconds.
        </p>
      )}
      {page && run ? <RunPanels page={page} run={run} /> : !failing && <Note>{empty(page)}</Note>}
    </Section>
  );
}
