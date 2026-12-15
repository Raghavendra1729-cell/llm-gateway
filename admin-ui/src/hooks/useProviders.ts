import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { listProviders, setProviderEnabled } from "../api/admin";
import { POLL_MS } from "../api/queryClient";
import { useAdminKey } from "../auth/AdminKeyContext";

const providersKey = ["providers"];

export function useProviders() {
  const adminKey = useAdminKey();
  return useQuery({
    queryKey: providersKey,
    queryFn: ({ signal }) => listProviders(adminKey, signal),
    refetchInterval: POLL_MS,
  });
}

export function useToggleProvider() {
  const adminKey = useAdminKey();
  const client = useQueryClient();
  return useMutation({
    mutationFn: (v: { name: string; enabled: boolean }) =>
      setProviderEnabled(adminKey, v.name, v.enabled),
    onSuccess: () => client.invalidateQueries({ queryKey: providersKey }),
  });
}
