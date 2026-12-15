import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it } from "vitest";
import { LiveIndicator } from "../components/LiveIndicator";
import { renderPage } from "./helpers";

let calls = 0;

function Probe() {
  const query = useQuery({
    queryKey: ["live-probe"],
    queryFn: () => {
      if (calls++ > 0) throw new Error("down");
      return Promise.resolve("on screen");
    },
  });
  return (
    <>
      <LiveIndicator />
      <button type="button" onClick={() => void query.refetch()}>refetch</button>
      <p>{query.data}</p>
    </>
  );
}

it("shows live, then reconnecting with the last update time, keeping the data", async () => {
  calls = 0;
  renderPage(<Probe />);
  expect(screen.getByText("Connecting")).toBeInTheDocument();
  expect(await screen.findByText(/^Live, updated \d+ s ago$/)).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "refetch" }));
  await waitFor(() => expect(screen.getByText(/^Reconnecting, last update \d\d:\d\d:\d\d$/)).toBeInTheDocument());
  expect(screen.getByText("on screen")).toBeInTheDocument();
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
});

it("does not show reconnecting when fetching the next page fails", async () => {
  function Pages() {
    const query = useInfiniteQuery({
      queryKey: ["live-pages"],
      initialPageParam: 0,
      queryFn: ({ pageParam }) => {
        if (pageParam > 0) throw new Error("page down");
        return Promise.resolve(["first"]);
      },
      getNextPageParam: () => 1,
    });
    return (
      <>
        <LiveIndicator />
        <button type="button" onClick={() => void query.fetchNextPage()}>more</button>
        <p>{query.isFetchNextPageError ? "next failed" : "idle"}</p>
      </>
    );
  }
  renderPage(<Pages />);
  await screen.findByText(/^Live, updated/);
  await userEvent.click(screen.getByRole("button", { name: "more" }));
  expect(await screen.findByText("next failed")).toBeInTheDocument();
  expect(screen.queryByText(/Reconnecting/)).not.toBeInTheDocument();
});
