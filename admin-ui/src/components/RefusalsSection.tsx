import { useSearchParams } from "react-router-dom";
import type { Refusal } from "../api/types";
import { useRefusals } from "../hooks/useRefusals";
import { formatNumber } from "../lib/format";
import { REFUSAL_REASONS, refusalReason } from "../lib/refusals";
import { DataTable, type Column } from "./DataTable";
import { EmptyState } from "./EmptyState";
import { QueryView } from "./QueryView";
import { Chip } from "./StatusChip";
import { Time } from "./Time";

export function RefusalsSection({ keyName }: { keyName: (id: string) => string }) {
  const [params, setParams] = useSearchParams();
  const status = params.get("reason") ?? "";
  const setStatus = (value: string) =>
    setParams(
      (current) => {
        const next = new URLSearchParams(current);
        if (value) next.set("reason", value);
        else next.delete("reason");
        return next;
      },
      { replace: true },
    );
  const refusals = useRefusals(status || undefined);

  const columns: Column<Refusal>[] = [
    { header: "Minute", cell: (row) => <Time value={row.minute} /> },
    { header: "Key", cell: (row) => keyName(row.key_id) },
    { header: "Reason", cell: (row) => <Chip tone="warn" dot="filled" label={refusalReason(row.status).label} /> },
    { header: "Count", cell: (row) => formatNumber(row.count), align: "right" },
  ];

  return (
    <section className="mt-10" aria-labelledby="refusals-title">
      <div className="mb-3 flex flex-wrap items-end justify-between gap-4">
        <h2 id="refusals-title" className="text-md font-semibold">Refused requests</h2>
        <label className="block">
          <span className="mb-1 block text-ink-2">Reason</span>
          <select value={status} onChange={(e) => setStatus(e.target.value)} className="input w-48">
            <option value="">All</option>
            {REFUSAL_REASONS.map((reason) => (
              <option key={reason.value} value={reason.value}>{reason.label}</option>
            ))}
          </select>
        </label>
      </div>
      <QueryView query={refusals}>
        {(data) =>
          data.length === 0 ? (
            <EmptyState>No refused requests yet.</EmptyState>
          ) : (
            <DataTable columns={columns} rows={data} rowKey={(row) => `${row.minute}|${row.key_id}|${row.status}`} />
          )
        }
      </QueryView>
    </section>
  );
}
