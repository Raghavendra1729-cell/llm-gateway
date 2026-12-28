import { MutationCache, QueryCache, QueryClient } from "@tanstack/react-query";
import { ApiError } from "./client";

export const POLL_MS = 5000;

export function createQueryClient(onUnauthorized: () => void): QueryClient {
  const check = (error: unknown) => {
    if (error instanceof ApiError && error.status === 401) onUnauthorized();
  };
  return new QueryClient({
    queryCache: new QueryCache({ onError: check }),
    mutationCache: new MutationCache({ onError: check }),
    // "always": without a network a call fails at once and the page says so, instead of waiting in silence.
    defaultOptions: {
      queries: {
        networkMode: "always",
        retry: (count, error) => !(error instanceof ApiError) && count < 1,
      },
      mutations: { networkMode: "always" },
    },
  });
}
