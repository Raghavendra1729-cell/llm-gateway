import { keepPreviousData, useQuery } from "@tanstack/react-query";
import {
  getDemoProgress,
  getPublicProviders,
  getPublicRequests,
  getPublicSummary,
  getPublicTimeseries,
  type PublicRange,
} from "../api/public";

// The server is small, so the public page refreshes slowly. Hidden tabs do not poll.
export const PUBLIC_POLL_MS = 15_000;
// While an example run is going the page follows it closely.
export const FAST_POLL_MS = 2_000;

const live = (fast: boolean) =>
  ({ refetchInterval: fast ? FAST_POLL_MS : PUBLIC_POLL_MS, refetchIntervalInBackground: false }) as const;

export const usePublicSummary = (fast = false) =>
  useQuery({ queryKey: ["public", "summary"], queryFn: ({ signal }) => getPublicSummary(signal), ...live(fast) });

export const usePublicTimeseries = (range: PublicRange, fast = false) =>
  useQuery({
    queryKey: ["public", "timeseries", range],
    queryFn: ({ signal }) => getPublicTimeseries(range, signal),
    placeholderData: keepPreviousData,
    ...live(fast),
  });

export const usePublicProviders = (fast = false) =>
  useQuery({ queryKey: ["public", "providers"], queryFn: ({ signal }) => getPublicProviders(signal), ...live(fast) });

export const usePublicRequests = (fast = false) =>
  useQuery({
    queryKey: ["public", "requests"],
    queryFn: ({ signal }) => getPublicRequests(undefined, signal),
    ...live(fast),
  });

export const useDemoProgress = (runId: string | null) =>
  useQuery({
    queryKey: ["demo", "progress", runId],
    queryFn: ({ signal }) => getDemoProgress(runId!, signal),
    enabled: runId !== null,
    refetchInterval: (query) => (query.state.data?.finished ? false : FAST_POLL_MS),
    refetchIntervalInBackground: false,
  });
