import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useMemo } from "react";
import { createKey, listKeys, patchKey } from "../api/admin";
import { POLL_MS } from "../api/queryClient";
import type { KeyPatch, NewKey } from "../api/types";
import { useAdminKey } from "../auth/AdminKeyContext";
import { shortId } from "../lib/format";

const keysKey = ["keys"];

export function useKeys() {
  const adminKey = useAdminKey();
  return useQuery({
    queryKey: keysKey,
    queryFn: ({ signal }) => listKeys(adminKey, signal),
    refetchInterval: POLL_MS,
  });
}

/** Names a key by its id, or shows a short id until the names are loaded. */
export function useKeyName(): (id: string) => string {
  const { data } = useKeys();
  return useMemo(() => {
    const names = new Map(data?.map((apiKey) => [apiKey.id, apiKey.name]));
    return (id) => names.get(id) ?? shortId(id);
  }, [data]);
}

function useKeyMutation<V, R>(run: (adminKey: string, vars: V) => Promise<R>) {
  const adminKey = useAdminKey();
  const client = useQueryClient();
  return useMutation({
    mutationFn: (vars: V) => run(adminKey, vars),
    onSuccess: () => client.invalidateQueries({ queryKey: keysKey }),
  });
}

export const useCreateKey = () =>
  useKeyMutation((adminKey, body: NewKey) => createKey(adminKey, body));

export const usePatchKey = () =>
  useKeyMutation((adminKey, v: { id: string; body: KeyPatch }) => patchKey(adminKey, v.id, v.body));
