import { useQuery } from "@tanstack/react-query";
import { getSummary } from "../api/admin";
import { POLL_MS } from "../api/queryClient";
import { useAdminKey } from "../auth/AdminKeyContext";

export function useSummary() {
  const adminKey = useAdminKey();
  return useQuery({
    queryKey: ["summary"],
    queryFn: ({ signal }) => getSummary(adminKey, signal),
    refetchInterval: POLL_MS,
  });
}
