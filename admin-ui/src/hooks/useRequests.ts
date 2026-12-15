import { useInfiniteQuery } from "@tanstack/react-query";
import { listRequests } from "../api/admin";
import { POLL_MS } from "../api/queryClient";
import type { RequestQuery } from "../api/types";
import { useAdminKey } from "../auth/AdminKeyContext";

export function useRequests(filters: RequestQuery) {
  const adminKey = useAdminKey();
  return useInfiniteQuery({
    queryKey: ["requests", filters],
    queryFn: ({ pageParam, signal }) => listRequests(adminKey, filters, pageParam, signal),
    initialPageParam: undefined as number | undefined,
    getNextPageParam: (page) => page.next_cursor ?? undefined,
    refetchInterval: (query) => ((query.state.data?.pages.length ?? 1) > 1 ? false : POLL_MS),
  });
}
