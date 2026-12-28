import { useQuery } from "@tanstack/react-query";
import { getPublicPage } from "../api/public";

export const PUBLIC_PAGE = ["public", "page"];

// The server is small, so the page refreshes slowly. Hidden tabs do not poll.
export const POLL_S = 15;
// While an example run is going, the page follows it closely.
const LIVE_POLL_S = 2;

export const usePublicPage = () =>
  useQuery({
    queryKey: PUBLIC_PAGE,
    queryFn: ({ signal }) => getPublicPage(signal),
    refetchInterval: ({ state }) => (state.data?.run?.live ? LIVE_POLL_S : POLL_S) * 1000,
  });
