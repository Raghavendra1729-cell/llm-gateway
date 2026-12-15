import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import type { Provider } from "../api/types";
import { ProvidersPage } from "../pages/ProvidersPage";
import { json, renderPage } from "./helpers";

afterEach(() => vi.unstubAllGlobals());

const base: Provider = {
  name: "mock", state: "up", breaker: "closed", consecutive_failures: 0, since: null,
  last_latency_ms: 120, last_seen: new Date().toISOString(), enabled: true, events: [],
};

function serve(providers: Provider[]) {
  const fetchMock = vi.fn().mockImplementation(async (_url: string, init?: RequestInit) =>
    init?.method === "POST" ? json(providers[0]) : json(providers),
  );
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

it("shows a down provider with its open breaker", async () => {
  serve([{ ...base, state: "down", breaker: "open", consecutive_failures: 3 }]);
  renderPage(<ProvidersPage />);
  expect(await screen.findByText("Down")).toBeInTheDocument();
  expect(screen.getByText("Open")).toBeInTheDocument();
});

it("shows a half-open provider as probing", async () => {
  serve([{ ...base, breaker: "half_open" }]);
  renderPage(<ProvidersPage />);
  expect(await screen.findByText("Probing")).toBeInTheDocument();
});

it("lists events newest first with times and dates for older days", async () => {
  const today = new Date();
  const earlier = new Date(today.getTime() - 3 * 24 * 3600 * 1000);
  serve([{
    ...base,
    events: [
      { event: "up", created_at: today.toISOString() },
      { event: "breaker_closed", created_at: today.toISOString() },
      { event: "down", created_at: earlier.toISOString() },
    ],
  }]);
  renderPage(<ProvidersPage />);
  await screen.findByText("Back up");
  const texts = within(screen.getByRole("list")).getAllByRole("listitem").map((li) => li.textContent ?? "");
  expect(texts).toEqual([
    expect.stringContaining("Back up"),
    expect.stringContaining("Breaker closed"),
    expect.stringContaining("Marked down"),
  ]);
  expect(texts[0]).toMatch(/\d{2}:\d{2}:\d{2}/);
  expect(texts[2]).toContain(earlier.toLocaleDateString("en-GB"));
  expect(texts[0]).not.toContain(today.toLocaleDateString("en-GB"));
});

it("disables a provider through the admin api", async () => {
  const fetchMock = serve([base]);
  renderPage(<ProvidersPage />);
  await userEvent.click(await screen.findByRole("button", { name: "Disable" }));
  await waitFor(() =>
    expect(fetchMock).toHaveBeenCalledWith("/admin/providers/mock/disable", expect.objectContaining({ method: "POST" })),
  );
});

it("does not let an unconfigured provider be toggled", async () => {
  serve([{ ...base, state: "unconfigured" }]);
  renderPage(<ProvidersPage />);
  expect(await screen.findByRole("button", { name: "Disable" })).toBeDisabled();
});
