import { useMemo } from "react";
import { Link, useNavigate } from "react-router-dom";
import type { UsageRecord } from "../api/types";
import { DataTable, type Column } from "../components/DataTable";
import { EmptyState } from "../components/EmptyState";
import { ErrorState } from "../components/ErrorState";
import { Figure } from "../components/Figure";
import { TableSkeleton } from "../components/TableSkeleton";
import { PageTitle } from "../components/PageTitle";
import { ProviderLanes } from "../components/ProviderLanes";
import { RequestStatusChip } from "../components/RequestStatusChip";
import { useKeyName } from "../hooks/useKeys";
import { useProviders } from "../hooks/useProviders";
import { LATEST, useLatestRequests } from "../hooks/useLatestRequests";
import { useNewIds } from "../hooks/useNewIds";
import { useSummary } from "../hooks/useSummary";
import { Time } from "../components/Time";
import { curlExample } from "../lib/curlExample";
import { formatAdded, formatMs, formatNumber, openRequestLabel } from "../lib/format";
import { refusalReason, totalRefused } from "../lib/refusals";

const DASH = "–";

function TopReasons({ refused }: { refused: Partial<Record<string, number>> }) {
  const top = Object.entries(refused)
    .filter(([, count]) => (count ?? 0) > 0)
    .sort(([, a], [, b]) => (b ?? 0) - (a ?? 0))
    .slice(0, 3);
  return (
    <ul>
      {top.map(([reason, count]) => (
        <li key={reason}>
          {refusalReason(reason).label}: {formatNumber(count ?? 0)}
        </li>
      ))}
      <li>
        <Link to="/admin/refusals" className="text-accent underline underline-offset-2">See who was refused</Link>
      </li>
    </ul>
  );
}

export function OverviewPage() {
  const summary = useSummary();
  const providers = useProviders();
  const requests = useLatestRequests();
  const keyName = useKeyName();
  const navigate = useNavigate();

  const failed = [summary, providers, requests].filter((q) => q.data === undefined && q.isError);
  const latest = requests.data?.data;
  const newIds = useNewIds(useMemo(() => latest?.map((r) => r.request_id) ?? [], [latest]));
  const s = summary.data;
  const refused = s?.refused;
  const refusedTotal = totalRefused(refused);

  const columns: Column<UsageRecord>[] = [
    { header: "Time", cell: (r) => <Time value={r.created_at} /> },
    { header: "Key", cell: (r) => keyName(r.key_id) },
    { header: "Alias", hideOnPhone: true, cell: (r) => r.alias },
    { header: "Provider", cell: (r) => r.provider ?? DASH },
    { header: "Status", cell: (r) => <RequestStatusChip status={r.status} /> },
    { header: "Tokens in → out", hideOnPhone: true, align: "right", cell: (r) => `${formatNumber(r.prompt_tokens)} → ${formatNumber(r.completion_tokens)}` },
    { header: "Gateway", hideOnPhone: true, align: "right", cell: (r) => formatAdded(r.gateway_ms) },
    { header: "Total", hideOnPhone: true, align: "right", cell: (r) => formatMs(r.total_ms) },
  ];

  return (
    <>
      <PageTitle note="Real traffic of all keys, updated every 5 seconds.">Overview</PageTitle>
      {failed[0] && (
        <ErrorState
          error={failed[0].error!}
          onRetry={() => failed.forEach((query) => void query.refetch())}
        />
      )}
      <section className="mb-8">
        <h2 className="mb-3 text-md font-semibold">Today, since 00:00 UTC</h2>
        <div className="flex flex-wrap gap-x-10 gap-y-4">
          <Figure value={s ? formatNumber(s.requests) : DASH} label="requests" />
          <Figure
            value={s ? formatNumber(s.prompt_tokens + s.completion_tokens) : DASH}
            label="tokens"
            note={s ? `${formatNumber(s.prompt_tokens)} in, ${formatNumber(s.completion_tokens)} out` : undefined}
          />
          <Figure value={s ? formatNumber(s.failovers) : DASH} label="failovers" />
          {s && refused && (
            <Figure
              value={formatNumber(refusedTotal)}
              label="refused"
              tone={refusedTotal > 0 ? "warn" : undefined}
              note={refusedTotal > 0 ? <TopReasons refused={refused} /> : undefined}
            />
          )}
        </div>
      </section>
      <div className="mb-8">
        <ProviderLanes providers={providers.data} summary={s} providersFailed={providers.isError} summaryFailed={summary.isError} />
      </div>
      <section>
        <div className="mb-2 flex items-baseline justify-between">
          <h2 className="text-md font-semibold">Latest requests</h2>
          <Link to="/admin/requests" className="text-sm text-ink-2 hover:text-accent">View all</Link>
        </div>
        {latest === undefined ? (
          requests.isError ? null : <TableSkeleton rows={LATEST} />
        ) : latest.length === 0 ? (
          <EmptyState code={curlExample()}>No requests yet. Send one:</EmptyState>
        ) : (
          <DataTable
            columns={columns}
            rows={latest}
            rowKey={(r) => r.request_id}
            onRowClick={(r) => void navigate(`/admin/requests/${encodeURIComponent(r.request_id)}`)}
            rowLabel={(r) => openRequestLabel(r.request_id)}
            newKeys={newIds}
          />
        )}
      </section>
    </>
  );
}
