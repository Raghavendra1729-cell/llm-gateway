import { useMemo, useState } from "react";
import { getPublicRequests, type PublicRequest } from "../../api/public";
import { usePublicRequests } from "../../hooks/usePublic";
import { useNewIds } from "../../hooks/useNewIds";
import { formatAdded, formatMs, formatNumber } from "../../lib/format";
import { providerMs } from "../../lib/timing";
import { Button } from "../Button";
import { DataTable, type Column } from "../DataTable";
import { RequestStatusChip } from "../RequestStatusChip";
import { Time } from "../Time";
import { Panel, Unavailable } from "./Panel";

const DASH = "–";
const SHOWN_FIRST = 10;

const columns: Column<PublicRequest>[] = [
  { header: "Time", cell: (r) => <Time value={r.created_at} /> },
  { header: "App", cell: (r) => r.app ?? DASH },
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

export function RequestsPanel({ fast }: { fast: boolean }) {
  const first = usePublicRequests(fast);
  const [older, setOlder] = useState<PublicRequest[]>([]);
  // undefined: nothing older fetched yet, so the first page decides. null: the server has no more.
  const [olderCursor, setOlderCursor] = useState<number | null | undefined>(undefined);
  const [expanded, setExpanded] = useState(false);
  const [loading, setLoading] = useState(false);
  const [failed, setFailed] = useState(false);

  const head = first.data?.data;
  const rows = useMemo(() => {
    if (!head) return undefined;
    const seen = new Set(head.map((r) => r.id));
    return [...head, ...older.filter((r) => !seen.has(r.id))];
  }, [head, older]);
  const newIds = useNewIds(useMemo(() => head?.map((r) => r.id) ?? [], [head]));
  const cursor = olderCursor === undefined ? (first.data?.next_cursor ?? null) : olderCursor;

  const visible = expanded ? rows : rows?.slice(0, SHOWN_FIRST);
  const folded = (rows?.length ?? 0) > (visible?.length ?? 0);

  async function showMore() {
    setExpanded(true);
    if (folded || cursor === null) return;
    setLoading(true);
    setFailed(false);
    try {
      const page = await getPublicRequests(cursor);
      setOlder((current) => [...current, ...page.data]);
      setOlderCursor(page.next_cursor);
    } catch {
      setFailed(true);
    } finally {
      setLoading(false);
    }
  }

  return (
    <Panel title="Recent requests" note="Newest first. Prompts and answers are never stored.">
      {visible === undefined ? (
        <Unavailable>{first.isError ? "Recent requests are unavailable right now." : "Loading requests."}</Unavailable>
      ) : visible.length === 0 ? (
        <Unavailable>No requests have been recorded yet.</Unavailable>
      ) : (
        <>
          <div className="[&>div]:rounded-none [&>div]:border-0">
            <DataTable columns={columns} rows={visible} rowKey={(r) => r.id} newKeys={newIds} />
          </div>
          <div className="flex items-center justify-between gap-3 border-t border-rule px-4 py-3 text-sm text-ink-3">
            <span role={failed ? "alert" : undefined}>
              {failed ? "Could not load older requests. Try again." : `${formatNumber(visible.length)} shown`}
            </span>
            {folded || cursor !== null ? (
              <Button variant="secondary" onClick={() => void showMore()} disabled={loading}>
                {loading ? "Loading" : "Show more"}
              </Button>
            ) : (
              <span>That is every request on record.</span>
            )}
          </div>
        </>
      )}
    </Panel>
  );
}
