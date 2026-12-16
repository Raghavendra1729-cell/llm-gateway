import { useQueryClient } from "@tanstack/react-query";
import { useCallback, useMemo } from "react";
import { useNavigate, useParams, useSearchParams } from "react-router-dom";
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
import { Time } from "../components/Time";
import { curlExample } from "../lib/curlExample";
import { formatMs, formatNumber, openRequestLabel, shortId } from "../lib/format";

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

const FILTER_NAMES = ["key_id", "provider", "status", "client_request_id"] as const;

function filtersFrom(params: URLSearchParams): RequestQuery {
  const filters: RequestQuery = {};
  for (const name of FILTER_NAMES) {
    const value = params.get(name);
    if (value) filters[name] = value;
  }
  if (params.get("failovers_gt0") === "true") filters.failovers_gt0 = true;
  return filters;
}

function searchFor(filters: RequestQuery, params: URLSearchParams): string {
  const next = new URLSearchParams(params);
  for (const name of [...FILTER_NAMES, "failovers_gt0"] as const) {
    const value = filters[name];
    if (value) next.set(name, String(value));
    else next.delete(name);
  }
  const text = next.toString();
  return text ? `?${text}` : "";
}

export function RequestsPage() {
  const [params] = useSearchParams();
  const filters = useMemo(() => filtersFrom(params), [params]);
  const { requestId } = useParams();
  const navigate = useNavigate();
  const search = params.toString() ? `?${params.toString()}` : "";
  const client = useQueryClient();
  const requests = useRequests(filters);
  const keys = useKeys();
  const names = useMemo(() => new Map((keys.data ?? []).map((apiKey) => [apiKey.id, apiKey.name])), [keys.data]);
  const keyName = (id: string) => names.get(id) ?? shortId(id);

  const columns: Column<UsageRecord>[] = [
    { header: "Time", cell: (record) => <Time value={record.created_at} /> },
    { header: "Key", cell: (record) => keyName(record.key_id) },
    { header: "Alias", cell: (record) => record.alias },
    { header: "Provider", cell: (record) => <ProviderCell provider={record.provider} failovers={record.failovers} /> },
    { header: "Status", cell: (record) => <RequestStatusChip status={record.status} /> },
    {
      header: "Tokens in → out",
      cell: (record) => `${formatNumber(record.prompt_tokens)} → ${formatNumber(record.completion_tokens)}`,
      align: "right",
    },
    { header: "First token", cell: (record) => formatMs(record.ttft_ms), align: "right" },
    { header: "Total", cell: (record) => formatMs(record.total_ms), align: "right" },
    { header: "Overhead", cell: (record) => formatMs(record.gateway_ms), align: "right" },
  ];

  function changeFilters(next: RequestQuery) {
    void navigate({ pathname: "/admin/requests", search: searchFor(next, params) }, { replace: true });
  }

  const closePanel = useCallback(() => void navigate({ pathname: "/admin/requests", search }), [navigate, search]);
  const openRow = (record: UsageRecord) =>
    void navigate({ pathname: `/admin/requests/${encodeURIComponent(record.request_id)}`, search });

  const rows = useMemo(() => requests.data?.pages.flatMap((page) => page.data) ?? [], [requests.data]);
  const newIds = useNewIds(useMemo(() => rows.map((record) => record.id), [rows]));
  const loaded = requestId ? rows.find((record) => record.request_id === requestId) : undefined;

  return (
    <>
      <PageTitle>Requests</PageTitle>
      <RequestFilters key={filters.client_request_id ?? ""} filters={filters} onChange={changeFilters} />
      {requests.error && !requests.data && <ErrorState error={requests.error} onRetry={() => void requests.refetch()} />}
      {requests.isPending && !requests.error && <TableSkeleton />}
      {requests.data && rows.length === 0 &&
        (Object.values(filters).some(Boolean) ? (
          <EmptyState>No requests match these filters.</EmptyState>
        ) : (
          <EmptyState code={curlExample()}>No requests yet. Send one:</EmptyState>
        ))}
      {rows.length > 0 && (
        <>
          <DataTable columns={columns} rows={rows} rowKey={(record) => record.id} selectedKey={loaded?.id} onRowClick={openRow} rowLabel={(record) => openRequestLabel(record.request_id)} newKeys={newIds} />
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
