import { useQuery } from "@tanstack/react-query";
import { listRequests } from "../api/admin";
import { POLL_MS } from "../api/queryClient";
import { useAdminKey } from "../auth/AdminKeyContext";

export const LATEST = 8;

export function useLatestRequests() {
  const adminKey = useAdminKey();
  return useQuery({
    queryKey: ["latest-requests"],
    queryFn: ({ signal }) => listRequests(adminKey, {}, undefined, signal, LATEST),
    refetchInterval: POLL_MS,
  });
}
