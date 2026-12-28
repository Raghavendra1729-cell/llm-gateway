import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterAll, expect, it, vi } from "vitest";
import type { Provider, Summary } from "../api/types";
import { ProviderLanes } from "../components/ProviderLanes";

vi.useFakeTimers({ toFake: ["Date"] });
vi.setSystemTime(Date.parse("2026-12-14T10:30:20Z"));
afterAll(() => vi.useRealTimers());

const base: Provider = {
  name: "p", state: "up", breaker: "closed", consecutive_failures: 0, since: null,
  last_latency_ms: 420, last_seen: new Date().toISOString(), enabled: true, health_check: true, events: [],
};
const minuteAgo = (n: number) => new Date(Math.floor(Date.now() / 60_000) * 60_000 - n * 60_000).toISOString();

const providers: Provider[] = [
  { ...base, name: "healthy" },
  { ...base, name: "probing", breaker: "half_open" },
  { ...base, name: "tripped", breaker: "open" },
  { ...base, name: "dead", state: "down", breaker: "open", consecutive_failures: 3 },
  {
    ...base, name: "back",
    events: [
      { event: "breaker_open", created_at: minuteAgo(10) },
      { event: "up", created_at: minuteAgo(2) },
    ],
  },
];

const summary: Summary = {
  day: "2026-12-14", requests: 212, prompt_tokens: 0, completion_tokens: 0, failovers: 0,
  per_minute: [
    { minute: minuteAgo(0), provider: "healthy", requests: 200 },
    { minute: minuteAgo(5), provider: "healthy", requests: 12 },
    { minute: minuteAgo(3), provider: "back", requests: 4 },
  ],
  refused: {},
  refused_per_minute: [],
};

const renderLanes = () => render(<MemoryRouter><ProviderLanes providers={providers} summary={summary} /></MemoryRouter>);

it("shows a lane for each provider in its own state", () => {
  renderLanes();
  expect(screen.getAllByText("Up")).toHaveLength(2);
  expect(screen.getByText("Probing")).toBeInTheDocument();
  expect(screen.getByText("Breaker open")).toBeInTheDocument();
  expect(screen.getByText("Down")).toBeInTheDocument();
  expect(screen.getByText(/breaker open, 3 failures in a row/)).toBeInTheDocument();
});

it("describes the strip and shows the hour count", () => {
  renderLanes();
  expect(screen.getByRole("img", { name: /^212 requests in the last 60 minutes, last at \d\d:\d\d:\d\d$/ })).toBeInTheDocument();
  expect(screen.getByText("212")).toBeInTheDocument();
  expect(screen.getAllByRole("img", { name: "No requests in the last 60 minutes" })).toHaveLength(3);
});

it("keeps a recovered provider's traffic visible", () => {
  renderLanes();
  expect(screen.getByRole("img", { name: /^4 requests in the last 60 minutes/ })).toBeInTheDocument();
});

it("links each provider lane to its detail", () => {
  renderLanes();
  expect(screen.getByRole("link", { name: /^healthy.*212 requests in the last 60 minutes/ })).toHaveAttribute("href", "/admin/providers#healthy");
});
