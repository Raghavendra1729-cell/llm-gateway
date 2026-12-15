import type { UseQueryResult } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { useNow } from "../hooks/useNow";
import { ErrorState } from "./ErrorState";
import { TableSkeleton } from "./TableSkeleton";

const STALE_AFTER_MS = 15_000;

type Props<T> = { query: UseQueryResult<T>; loading?: ReactNode; children: (data: T) => ReactNode };

function Wrapper({ dimSince, children }: { dimSince: number | null; children: ReactNode }) {
  const now = useNow();
  const stale = dimSince !== null && now - dimSince > STALE_AFTER_MS;
  return <div className={stale ? "opacity-70" : undefined}>{children}</div>;
}

export function QueryView<T>({ query, loading, children }: Props<T>) {
  if (query.data === undefined) {
    return query.error ? (
      <ErrorState error={query.error} onRetry={() => void query.refetch()} />
    ) : (
      (loading ?? <TableSkeleton />)
    );
  }
  return <Wrapper dimSince={query.isError ? query.dataUpdatedAt : null}>{children(query.data)}</Wrapper>;
}
