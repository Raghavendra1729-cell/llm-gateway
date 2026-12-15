import { useQueryClient } from "@tanstack/react-query";
import { useCallback, useMemo, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import type { RequestQuery, UsageRecord } from "../api/types";
import { Button } from "../components/Button";
import { DataTable, type Column } from "../components/DataTable";
import { EmptyState } from "../components/EmptyState";
import { ErrorState, errorMessage } from "../components/ErrorState";
import { PageTitle } from "../components/PageTitle";
import { RequestFilters } from "../components/RequestFilters";
import { RequestPanel } from "../components/RequestPanel";
import { RequestStatusChip } from "../components/RequestStatusChip";
import { RefusalsSection } from "../components/RefusalsSection";
import { Chip } from "../components/StatusChip";
import { TableSkeleton } from "../components/TableSkeleton";
import { useNewIds } from "../hooks/useNewIds";
import { useKeys } from "../hooks/useKeys";
import { useRequests } from "../hooks/useRequests";
import { CURL_EXAMPLE } from "../lib/curlExample";
import { clock, formatMs, formatNumber, openRequestLabel, shortId } from "../lib/format";

function ProviderCell({ provider, failovers }: { provider: string | null; failovers: number }) {
  const name = provider ?? "–";
  if (failovers <= 0) return <>{name}</>;
  return (
    <span className="inline-flex items-center gap-2 whitespace-nowrap">
      <span>{name}</span>
      <Chip tone="warn" dot="filled" label={`Failover ${formatNumber(failovers)}`} />
    </span>
  );
}

export function RequestsPage() {
  const [filters, setFilters] = useState<RequestQuery>({});
  const { requestId } = useParams();
  const navigate = useNavigate();
  const client = useQueryClient();
  const requests = useRequests(filters);
  const keys = useKeys();
  const names = useMemo(() => new Map((keys.data ?? []).map((apiKey) => [apiKey.id, apiKey.name])), [keys.data]);
  const keyName = (id: string) => names.get(id) ?? shortId(id);

  const columns: Column<UsageRecord>[] = [
    { header: "Time", cell: (record) => clock(record.created_at) },
    { header: "Key", cell: (record) => keyName(record.key_id) },
    { header: "Alias", cell: (record) => record.alias },
    { header: "Provider", cell: (record) => <ProviderCell provider={record.provider} failovers={record.failovers} /> },
    { header: "Status", cell: (record) => <RequestStatusChip status={record.status} /> },
    {
      header: "Tokens",
      cell: (record) => `${formatNumber(record.prompt_tokens)} → ${formatNumber(record.completion_tokens)}`,
      align: "right",
    },
    { header: "First token", cell: (record) => formatMs(record.ttft_ms), align: "right" },
    { header: "Total", cell: (record) => formatMs(record.total_ms), align: "right" },
    { header: "Overhead", cell: (record) => formatMs(record.gateway_ms), align: "right" },
  ];

  function changeFilters(next: RequestQuery) {
    setFilters(next);
    if (requestId) void navigate("/requests");
  }

  const closePanel = useCallback(() => void navigate("/requests"), [navigate]);

  const rows = useMemo(() => requests.data?.pages.flatMap((page) => page.data) ?? [], [requests.data]);
  const newIds = useNewIds(useMemo(() => rows.map((record) => record.id), [rows]));
  const loaded = requestId ? rows.find((record) => record.request_id === requestId) : undefined;

  return (
    <>
      <PageTitle>Requests</PageTitle>
      <RequestFilters filters={filters} onChange={changeFilters} />
      {requests.error && !requests.data && <ErrorState error={requests.error} onRetry={() => void requests.refetch()} />}
      {requests.isPending && !requests.error && <TableSkeleton />}
      {requests.data && rows.length === 0 &&
        (Object.values(filters).some(Boolean) ? (
          <EmptyState>No requests match these filters.</EmptyState>
        ) : (
          <EmptyState code={CURL_EXAMPLE}>No requests yet. Send one:</EmptyState>
        ))}
      {rows.length > 0 && (
        <>
          <DataTable columns={columns} rows={rows} rowKey={(record) => record.id} selectedKey={loaded?.id} onRowClick={(record) => void navigate(`/requests/${encodeURIComponent(record.request_id)}`)} rowLabel={(record) => openRequestLabel(record.request_id)} newKeys={newIds} />
          {requests.isFetchNextPageError && <p role="alert" className="mt-4 text-base text-bad">Couldn't load more: {requests.error ? errorMessage(requests.error) : "Request failed"}</p>}
          {(requests.data?.pages.length ?? 0) > 1 && (
            <p className="mt-4 text-sm text-ink-2">
              Live updates are paused while older pages are open.{" "}
              <Button variant="quiet" onClick={() => void client.resetQueries({ queryKey: ["requests", filters] })}>Back to latest</Button>
            </p>
          )}
          {requests.hasNextPage && (
            <Button className="mt-4" disabled={requests.isFetchingNextPage} onClick={() => requests.fetchNextPage()}>
              Load more
            </Button>
          )}
        </>
      )}
      <RefusalsSection keyName={keyName} />
      {requestId && <RequestPanel requestId={requestId} loaded={loaded} keyName={keyName} onClose={closePanel} />}
    </>
  );
}
