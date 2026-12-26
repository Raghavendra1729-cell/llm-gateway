import { useSearchParams } from "react-router-dom";
import type { Refusal } from "../api/types";
import { DataTable, type Column } from "../components/DataTable";
import { EmptyState } from "../components/EmptyState";
import { PageTitle } from "../components/PageTitle";
import { QueryView } from "../components/QueryView";
import { Chip } from "../components/StatusChip";
import { Time } from "../components/Time";
import { useKeyName } from "../hooks/useKeys";
import { useRefusals } from "../hooks/useRefusals";
import { formatNumber } from "../lib/format";
import { REFUSAL_REASONS, refusalReason } from "../lib/refusals";

export function RefusalsPage() {
  const [params, setParams] = useSearchParams();
  const reason = params.get("reason") ?? "";
  const refusals = useRefusals(reason || undefined);
  const keyName = useKeyName();

  const columns: Column<Refusal>[] = [
    { header: "Minute", cell: (row) => <Time value={row.minute} minute /> },
    { header: "Key", cell: (row) => keyName(row.key_id) },
    { header: "Reason", cell: (row) => <Chip tone="warn" dot="filled" label={refusalReason(row.status).label} /> },
    { header: "Count", cell: (row) => formatNumber(row.count), align: "right" },
  ];

  return (
    <>
      <PageTitle note="Requests a limit turned away before any provider was asked. Counted per minute, key and reason.">Refusals</PageTitle>
      <label className="mb-4 block w-fit">
        <span className="mb-1 block text-ink-2">Reason</span>
        <select value={reason} onChange={(e) => setParams(e.target.value ? { reason: e.target.value } : {}, { replace: true })} className="input w-52">
          <option value="">Any</option>
          {REFUSAL_REASONS.map((entry) => (
            <option key={entry.value} value={entry.value}>{entry.label}</option>
          ))}
        </select>
      </label>
      <QueryView query={refusals}>
        {(data) =>
          data.length === 0 ? (
            <EmptyState>{reason ? "Nothing was refused for this reason." : "No refused requests yet."}</EmptyState>
          ) : (
            <DataTable columns={columns} rows={data} rowKey={(row) => `${row.minute}|${row.key_id}|${row.status}`} />
          )
        }
      </QueryView>
    </>
  );
}
