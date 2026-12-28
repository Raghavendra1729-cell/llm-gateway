import { useMemo, useState } from "react";
import type { Run, RunRequest } from "../../api/public";
import { useNewIds } from "../../hooks/useNewIds";
import { formatAdded, formatMs, formatNumber, fullTime } from "../../lib/format";
import { endedAt } from "../../lib/run";
import { providerMs } from "../../lib/timing";
import { Button } from "../Button";
import { DataTable, type Column } from "../DataTable";
import { RequestStatusChip } from "../RequestStatusChip";
import { Panel } from "./Panel";

const DASH = "–";
const SHOWN_FIRST = 10;

const columnsFor = (run: Run): Column<RunRequest>[] => [
  {
    header: "Ended at",
    cell: (r) => <time dateTime={r.created_at} title={fullTime(r.created_at)} className="whitespace-nowrap">{endedAt(run, r).toFixed(1)} s</time>,
  },
  { header: "App", cell: (r) => r.app },
  { header: "Model", hideOnPhone: true, cell: (r) => r.alias },
  { header: "Provider", hideOnPhone: true, cell: (r) => r.provider ?? DASH },
  { header: "Status", cell: (r) => <RequestStatusChip status={r.status} /> },
  {
    header: "Tokens in → out",
    align: "right",
    hideOnPhone: true,
    cell: (r) => `${r.tokens_estimated ? "~" : ""}${formatNumber(r.prompt_tokens)} → ${formatNumber(r.completion_tokens)}`,
  },
  { header: "Failovers", align: "right", hideOnPhone: true, cell: (r) => (r.failovers > 0 ? formatNumber(r.failovers) : DASH) },
  { header: "Gateway", align: "right", hideOnPhone: true, cell: (r) => formatAdded(r.gateway_ms) },
  { header: "Provider time", align: "right", hideOnPhone: true, cell: (r) => formatMs(providerMs(r)) },
  { header: "Total", align: "right", cell: (r) => formatMs(r.total_ms) },
];

export function RequestsPanel({ run }: { run: Run }) {
  const { requests } = run;
  const [all, setAll] = useState(false);
  const newKeys = useNewIds(useMemo(() => requests.map((r) => r.n), [requests]));
  return (
    <Panel title="Requests of this run" note="Newest first, without the refused ones. Prompts and answers are never stored.">
      {requests.length === 0 ? (
        <p className="px-4 py-8 text-center text-sm text-ink-3">The first requests are on their way.</p>
      ) : (
        <div className="[&>div]:rounded-none [&>div]:border-0">
          <DataTable columns={columnsFor(run)} rows={all ? requests : requests.slice(0, SHOWN_FIRST)} rowKey={(r) => r.n} newKeys={newKeys} />
        </div>
      )}
      {requests.length > SHOWN_FIRST && (
        <div className="border-t border-rule px-4 py-3">
          <Button variant="secondary" aria-expanded={all} onClick={() => setAll(!all)}>
            {all ? `Show only the newest ${SHOWN_FIRST}` : `Show all ${formatNumber(requests.length)}`}
          </Button>
        </div>
      )}
    </Panel>
  );
}
