import { useQuery } from "@tanstack/react-query";
import { listRefusals } from "../api/admin";
import { POLL_MS } from "../api/queryClient";
import { useAdminKey } from "../auth/AdminKeyContext";

export function useRefusals(status: string | undefined) {
  const adminKey = useAdminKey();
  return useQuery({
    queryKey: ["refusals", status],
    queryFn: ({ signal }) => listRefusals(adminKey, status, signal),
    refetchInterval: POLL_MS,
  });
}
