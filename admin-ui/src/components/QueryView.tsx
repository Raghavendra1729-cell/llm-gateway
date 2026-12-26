import type { UseQueryResult } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { useNow } from "../hooks/useNow";
import { formatTime } from "../lib/format";
import { ErrorState } from "./ErrorState";
import { TableSkeleton } from "./TableSkeleton";

const STALE_AFTER_MS = 15_000;

type Props<T> = { query: UseQueryResult<T>; loading?: ReactNode; children: (data: T) => ReactNode };

function StaleNote({ since }: { since: number }) {
  const now = useNow();
  if (now - since <= STALE_AFTER_MS) return null;
  return (
    <p role="status" className="mb-3 rounded-sm border border-rule bg-warn-soft px-3 py-2 text-warn">
      The gateway is not answering. This is what it said at {formatTime(since)}.
    </p>
  );
}

export function QueryView<T>({ query, loading, children }: Props<T>) {
  if (query.data === undefined) {
    return query.error ? (
      <ErrorState error={query.error} onRetry={() => void query.refetch()} />
    ) : (
      (loading ?? <TableSkeleton />)
    );
  }
  return (
    <>
      {query.isError && <StaleNote since={query.dataUpdatedAt} />}
      {children(query.data)}
    </>
  );
}
