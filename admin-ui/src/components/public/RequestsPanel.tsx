import { useMemo, useState } from "react";
import { getPublicRequests, type PublicRequest } from "../../api/public";
import { usePublicRequests } from "../../hooks/usePublic";
import { useNewIds } from "../../hooks/useNewIds";
import { formatMs, formatNumber } from "../../lib/format";
import { Button } from "../Button";
import { DataTable, type Column } from "../DataTable";
import { RequestStatusChip } from "../RequestStatusChip";
import { Time } from "../Time";
import { Panel, Unavailable } from "./Panel";

const DASH = "–";

const columns: Column<PublicRequest>[] = [
  { header: "Time", cell: (r) => <Time value={r.created_at} /> },
  {
    header: "Key",
    cell: (r) =>
      r.key === "demo" ? (
        <span className="rounded-sm bg-accent-soft px-1.5 py-0.5 text-xs text-accent" title="Sent by the Send 10 test requests button">demo</span>
      ) : (
        <span className="whitespace-nowrap font-mono text-xs">{r.key}</span>
      ),
  },
  { header: "App", cell: (r) => r.app ?? DASH },
  {
    header: "Model",
    cell: (r) => (
      <span title={r.model ?? undefined}>
        {r.alias}
        {r.model && <span className="block max-w-48 truncate text-xs text-ink-3">{r.model}</span>}
      </span>
    ),
  },
  { header: "Provider", cell: (r) => r.provider ?? DASH },
  { header: "Status", cell: (r) => <RequestStatusChip status={r.status} /> },
  {
    header: "Tokens in → out",
    align: "right",
    cell: (r) => `${r.tokens_estimated ? "~" : ""}${formatNumber(r.prompt_tokens)} → ${formatNumber(r.completion_tokens)}`,
  },
  { header: "Failovers", align: "right", cell: (r) => (r.failovers > 0 ? formatNumber(r.failovers) : DASH) },
  { header: "First token", align: "right", cell: (r) => formatMs(r.ttft_ms) },
  { header: "Total", align: "right", cell: (r) => formatMs(r.total_ms) },
];

export function RequestsPanel({ fast = false }: { fast?: boolean }) {
  const first = usePublicRequests(fast);
  const [older, setOlder] = useState<PublicRequest[]>([]);
  // undefined: nothing older fetched yet, so the first page decides. null: the server has no more.
  const [olderCursor, setOlderCursor] = useState<number | null | undefined>(undefined);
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

  async function loadOlder() {
    if (cursor === null) return;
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
    <Panel title="Recent requests" note="Live, newest first. Prompts are never stored. First token: time until the answer starts.">
      {rows === undefined ? (
        <Unavailable>{first.isError ? "Recent requests are unavailable right now." : "Loading requests."}</Unavailable>
      ) : rows.length === 0 ? (
        <Unavailable>No requests have been recorded yet.</Unavailable>
      ) : (
        <>
          <div className="[&>div]:rounded-none [&>div]:border-0">
            <DataTable columns={columns} rows={rows} rowKey={(r) => r.id} newKeys={newIds} />
          </div>
          <div className="flex items-center justify-between gap-3 border-t border-rule px-4 py-3 text-sm text-ink-3">
            <span role={failed ? "alert" : undefined}>
              {failed ? "Could not load older requests. Try again." : `${formatNumber(rows.length)} shown`}
            </span>
            {cursor !== null ? (
              <Button variant="secondary" onClick={() => void loadOlder()} disabled={loading}>
                {loading ? "Loading" : "Older"}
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
