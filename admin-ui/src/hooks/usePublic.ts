import { keepPreviousData, useQuery } from "@tanstack/react-query";
import {
  getPublicProviders,
  getPublicRequests,
  getPublicSummary,
  getPublicTimeseries,
  type PublicRange,
} from "../api/public";

// The server is small, so the public page refreshes slowly. Hidden tabs do not poll.
export const PUBLIC_POLL_MS = 15_000;

const live = { refetchInterval: PUBLIC_POLL_MS, refetchIntervalInBackground: false } as const;

export const usePublicSummary = () =>
  useQuery({ queryKey: ["public", "summary"], queryFn: ({ signal }) => getPublicSummary(signal), ...live });

export const usePublicTimeseries = (range: PublicRange) =>
  useQuery({
    queryKey: ["public", "timeseries", range],
    queryFn: ({ signal }) => getPublicTimeseries(range, signal),
    placeholderData: keepPreviousData,
    ...live,
  });

export const usePublicProviders = () =>
  useQuery({ queryKey: ["public", "providers"], queryFn: ({ signal }) => getPublicProviders(signal), ...live });

export const usePublicRequests = () =>
  useQuery({ queryKey: ["public", "requests"], queryFn: ({ signal }) => getPublicRequests(undefined, signal), ...live });
