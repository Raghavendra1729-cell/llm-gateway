import { useQuery } from "@tanstack/react-query";
import { act, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import { QueryView } from "../components/QueryView";
import { renderPage } from "./helpers";

function Probe() {
  const query = useQuery({
    queryKey: ["probe"],
    queryFn: () => {
      if (probeCalls++ > 0) throw new Error("later failure");
      return Promise.resolve("cached value");
    },
    staleTime: 0,
  });
  return (
    <>
      <button type="button" onClick={() => void query.refetch()}>refetch</button>
      <p>{query.isError ? "failed" : "ok"}</p>
      <QueryView query={query}>{(value) => <p>{value}</p>}</QueryView>
    </>
  );
}

let probeCalls = 0;

afterEach(() => vi.useRealTimers());

it("keeps the data and shows no banner when a refetch fails", async () => {
  probeCalls = 0;
  renderPage(<Probe />);
  expect(await screen.findByText("cached value")).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "refetch" }));
  expect(await screen.findByText("failed")).toBeInTheDocument();
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  expect(screen.getByText("cached value")).toBeInTheDocument();
});

it("says how old the data is once an error has lasted 15 s", async () => {
  probeCalls = 0;
  vi.useFakeTimers({ toFake: ["Date", "setInterval", "clearInterval"], shouldAdvanceTime: false });
  vi.setSystemTime(Date.parse("2026-12-14T10:00:00Z"));
  renderPage(<Probe />);
  await screen.findByText("cached value");
  await userEvent.click(screen.getByRole("button", { name: "refetch" }), { delay: null });
  await screen.findByText("failed");
  expect(screen.queryByText(/The gateway is not answering/)).not.toBeInTheDocument();
  await act(async () => {
    vi.advanceTimersByTime(16_000);
  });
  expect(await screen.findByText(/The gateway is not answering\. This is what it said at/)).toBeInTheDocument();
  expect(screen.getByText("cached value")).toBeInTheDocument();
});

it("shows exactly one alert when the first load fails", async () => {
  probeCalls = 1;
  renderPage(<Probe />);
  expect(await screen.findAllByRole("alert")).toHaveLength(1);
  expect(screen.getByRole("button", { name: "Retry" })).toBeInTheDocument();
});
