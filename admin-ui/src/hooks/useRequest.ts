import { useQuery } from "@tanstack/react-query";
import { getRequest } from "../api/admin";
import { useAdminKey } from "../auth/AdminKeyContext";

export function useRequest(requestId: string, enabled: boolean) {
  const adminKey = useAdminKey();
  return useQuery({
    queryKey: ["request", requestId],
    queryFn: ({ signal }) => getRequest(adminKey, requestId, signal),
    enabled,
  });
}
