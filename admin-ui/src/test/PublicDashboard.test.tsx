import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { App } from "../App";
import { PublicDashboard } from "../pages/PublicDashboard";
import { AdminKeyProvider } from "../auth/AdminKeyContext";
import { json } from "./helpers";

beforeEach(() => localStorage.setItem("gw-tour-done", "1"));
afterEach(() => {
  vi.unstubAllGlobals();
  localStorage.clear();
});

const summary = {
  generated_at: "2026-12-17T10:00:00Z",
  window_hours: 24,
  all_time: { requests: 15400, tokens: 2_000_000, first_request_at: "2026-12-10T08:00:00Z" },
  window: {
    requests: 1532, ok: 1500, errors: 32, success_rate: 0.979, prompt_tokens: 41002, completion_tokens: 7208,
    failovers: 4, requests_with_failover: 3, p50_ms: 420, p95_ms: 1800, ttft_p50_ms: 210, ttft_p95_ms: 600,
    gateway_p50_ms: 4, gateway_p95_ms: 9, by_status: { ok: 1500 }, by_provider: { sasta: 1532 },
    tokens_by_model: [{ model: "llama-3", prompt_tokens: 41002, completion_tokens: 7208 }],
  },
  refused: { rate_limited: 7, budget_exceeded: 1 },
  refused_total: 8,
};

const point = (hour: number) => ({
  t: `2026-12-17T${String(hour).padStart(2, "0")}:00:00Z`, requests: 10 + hour, errors: hour % 3, tokens: 100, prompt_tokens: 60, completion_tokens: 40,
  p50_ms: 400, p95_ms: 1500, refused: 0,
});

const providers = {
  providers: [
    { name: "sasta", state: "up", breaker: "closed", last_latency_ms: 2500, last_seen: new Date().toISOString(), since: null, health_check: true, requests_24h: 1532, errors_24h: 32, p50_ms_24h: 420 },
  ],
  events: [{ provider: "sasta", event: "recovered", created_at: "2026-12-17T09:00:00Z" }],
};

const request = {
  id: 7, created_at: "2026-12-17T09:59:00Z", key: "key-ab12cd", app: "support-bot", alias: "chat", provider: "sasta", model: "llama-3",
  status: "ok", prompt_tokens: 12, completion_tokens: 34, tokens_estimated: false, failovers: 0, ttft_ms: 120, total_ms: 900, gateway_ms: 3,
};

function serve() {
  const fetchMock = vi.fn().mockImplementation(async (url: string) => {
    if (url.startsWith("/public/summary")) return json(summary);
    if (url.startsWith("/public/timeseries")) return json({ range: "24h", bucket: "hour", points: [point(1), point(2), point(3)] });
    if (url.startsWith("/public/providers")) return json(providers);
    if (url.startsWith("/public/requests")) return json({ data: [request], next_cursor: null });
    return json({}, 404);
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

function renderPublic() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <AdminKeyProvider>
      <QueryClientProvider client={client}>
        <MemoryRouter>
          <PublicDashboard />
        </MemoryRouter>
      </QueryClientProvider>
    </AdminKeyProvider>,
  );
}

it("shows the figures from the public endpoints without sending any admin header", async () => {
  const fetchMock = serve();
  renderPublic();
  expect(await screen.findByText("1.5k")).toBeInTheDocument();
  expect(screen.getByText("97.9%")).toBeInTheDocument();
  expect(screen.getByText("420 ms")).toBeInTheDocument();
  expect(screen.getByText("15.4k all time since 10 Dec 2026")).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Code on GitHub" })).toHaveAttribute("href", expect.stringContaining("llm-gateway"));
  expect(await screen.findByText("Rate limited")).toBeInTheDocument();
  expect(screen.getByText(/Read-only example data\. Real traffic is visible only to the admin/)).toBeInTheDocument();
  await screen.findByText("key-ab12cd");
  expect(fetchMock.mock.calls.length).toBeGreaterThanOrEqual(4);
  for (const [url, init] of fetchMock.mock.calls) {
    expect(url).toMatch(/^\/public\//);
    expect(url).not.toContain("traffic");
    expect(JSON.stringify((init as RequestInit | undefined)?.headers ?? {}).toLowerCase()).not.toContain("admin");
  }
});

it("links the login button to the admin area, and the admin area asks for the key", async () => {
  serve();
  render(
    <MemoryRouter>
      <App />
    </MemoryRouter>,
  );
  const button = screen.getByRole("link", { name: "Log in as admin" });
  expect(button).toHaveAttribute("href", "/admin");
  await userEvent.click(button);
  expect(await screen.findByLabelText("Admin key")).toBeInTheDocument();
});

it("shows the key hash in the requests table and nothing that looks like a secret", async () => {
  serve();
  renderPublic();
  const table = await screen.findByRole("table");
  expect(within(table).getByText("key-ab12cd")).toBeInTheDocument();
  expect(within(table).getByText("12 → 34")).toBeInTheDocument();
  expect(within(table).queryByText(/gw_/)).not.toBeInTheDocument();
  expect(table.textContent).not.toMatch(/gw_|sk-|bearer/i);
  expect(screen.queryByRole("button", { name: "Older" })).not.toBeInTheDocument();
});

it("stays calm when the database is down", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(json({ error: { message: "db down", type: "server", code: "db_unavailable" } }, 503)));
  renderPublic();
  expect(await screen.findByText(/Live data is unavailable right now/)).toBeInTheDocument();
  expect(screen.getByRole("heading", { level: 1, name: "LLM Gateway" })).toBeInTheDocument();
});

it("runs example traffic, shows its progress, stores the run id, and shows the limiter message when refused", async () => {
  localStorage.setItem("gw-demo-run", "old-run");
  const fetchMock = serve();
  const base = fetchMock.getMockImplementation()!;
  const bodies: unknown[] = [];
  fetchMock.mockImplementation(async (url: string, init?: RequestInit) => {
    if (url === "/public/demo") {
      expect(init?.method).toBe("POST");
      bodies.push(JSON.parse(String(init?.body)));
      return bodies.length === 1
        ? json({ run_id: "new-run", total: 45, expires_in_s: 1800 })
        : json({ error: { code: "demo_limited", message: "Demo limit reached, try again in an hour." } }, 429);
    }
    if (url === "/public/demo/new-run") {
      return json({ run_id: "new-run", total: 45, sent: 45, ok: 40, failed: 0, refused: 3, failovers: 2, finished: true });
    }
    return base(url);
  });
  renderPublic();
  await screen.findByText("key-ab12cd");
  expect(screen.getByText("support-bot")).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "Run example traffic" }));
  expect(await screen.findByText("45/45 sent · 40 ok · 2 failed over · 3 refused")).toBeInTheDocument();
  expect(bodies[0]).toEqual({ previous_run_id: "old-run" });
  expect(localStorage.getItem("gw-demo-run")).toBe("new-run");
  await userEvent.click(screen.getByRole("button", { name: "Run example traffic" }));
  expect(await screen.findByText("Demo limit reached, try again in an hour.")).toBeInTheDocument();
  expect(bodies[1]).toEqual({ previous_run_id: "new-run" });
});

it("shows the example banner and the new intro", async () => {
  serve();
  renderPublic();
  expect(screen.getByText("Example data: real metrics are admin-only.")).toBeInTheDocument();
  expect(screen.getByText(/only visible to the admin/)).toBeInTheDocument();
  await screen.findByText("key-ab12cd");
});

it("shows the empty state with the button when there is no example traffic", async () => {
  const fetchMock = serve();
  const base = fetchMock.getMockImplementation()!;
  fetchMock.mockImplementation(async (url: string) =>
    url.startsWith("/public/summary") ? json({ ...summary, window: { ...summary.window, requests: 0 } }) : base(url),
  );
  renderPublic();
  expect(await screen.findByText(/No example traffic yet\. Press Run example traffic/)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Run example traffic" })).toBeInTheDocument();
  expect(screen.queryByRole("region", { name: "Tokens" })).not.toBeInTheDocument();
});

it("shows the tour on the first visit, not after it is finished, and reopens from the header", async () => {
  localStorage.removeItem("gw-tour-done");
  serve();
  renderPublic();
  expect(screen.getByRole("dialog")).toHaveTextContent("Step 1 of 5");
  await userEvent.click(screen.getByRole("button", { name: "Next" }));
  expect(screen.getByRole("dialog")).toHaveTextContent("Step 2 of 5");
  await userEvent.keyboard("{Escape}");
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  expect(localStorage.getItem("gw-tour-done")).toBe("1");
  await userEvent.click(screen.getByRole("button", { name: "Take the tour" }));
  expect(screen.getByRole("dialog")).toHaveTextContent("Step 1 of 5");
});

it("does not show the tour again once it is done", () => {
  serve();
  renderPublic();
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
});

it("shows the token split and the busiest model", async () => {
  serve();
  renderPublic();
  expect(await screen.findByText("48,210")).toBeInTheDocument();
  expect(within(screen.getByRole("region", { name: "Tokens" })).getByText("llama-3")).toBeInTheDocument();
});
