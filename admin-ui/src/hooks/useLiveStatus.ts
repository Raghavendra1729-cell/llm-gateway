import { notifyManager, useQueryClient, type Query } from "@tanstack/react-query";
import { useCallback, useRef, useSyncExternalStore } from "react";

export type LiveStatus = { lastUpdated: number | null; failing: boolean };

const latestFetchFailed = (query: Query): boolean => {
  const { status, dataUpdatedAt, errorUpdatedAt, fetchFailureCount, fetchMeta } = query.state;
  if (fetchMeta && "fetchMore" in fetchMeta) return false;
  if (status === "error") return errorUpdatedAt >= dataUpdatedAt;
  return fetchFailureCount > 0 && dataUpdatedAt === 0;
};

export function useLiveStatus(): LiveStatus {
  const cache = useQueryClient().getQueryCache();
  const snapshot = useRef<LiveStatus>({ lastUpdated: null, failing: false });
  const subscribe = useCallback(
    (onChange: () => void) => cache.subscribe(notifyManager.batchCalls(onChange)),
    [cache],
  );
  const getSnapshot = useCallback(() => {
    let lastUpdated: number | null = null;
    let failing = false;
    for (const query of cache.getAll()) {
      if (!query.isActive()) continue;
      if (query.state.dataUpdatedAt > 0) lastUpdated = Math.max(lastUpdated ?? 0, query.state.dataUpdatedAt);
      if (latestFetchFailed(query)) failing = true;
    }
    const previous = snapshot.current;
    if (previous.lastUpdated !== lastUpdated || previous.failing !== failing) snapshot.current = { lastUpdated, failing };
    return snapshot.current;
  }, [cache]);
  return useSyncExternalStore(subscribe, getSnapshot);
}
