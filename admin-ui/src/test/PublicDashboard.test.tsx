import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, expect, it, vi } from "vitest";
import { App } from "../App";
import { PublicDashboard } from "../pages/PublicDashboard";
import { AdminKeyProvider } from "../auth/AdminKeyContext";
import { json } from "./helpers";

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
  t: `2026-12-17T${String(hour).padStart(2, "0")}:00:00Z`, requests: 10 + hour, errors: hour % 3, p50_ms: 400, p95_ms: 1500,
});

const providers = {
  providers: [
    { name: "sasta", state: "up", breaker: "closed", last_latency_ms: 2500, last_seen: new Date().toISOString(), since: null, health_check: true, requests_24h: 1532, errors_24h: 32, p50_ms_24h: 420 },
  ],
  events: [{ provider: "sasta", event: "recovered", created_at: "2026-12-17T09:00:00Z" }],
};

const request = {
  id: 7, created_at: "2026-12-17T09:59:00Z", key: "demo", app: "support-bot", alias: "chat", provider: "sasta", model: "llama-3",
  status: "ok", prompt_tokens: 12, completion_tokens: 34, tokens_estimated: false, failovers: 0, ttft_ms: 120, total_ms: 900, gateway_ms: 3,
};

function serve() {
  const fetchMock = vi.fn().mockImplementation(async (url: string) => {
    if (url.startsWith("/public/summary")) return json(summary);
    if (url.startsWith("/public/timeseries")) return json({ bucket_s: 5, points: [point(1), point(2), point(3)] });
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
  const totals = within(await screen.findByRole("region", { name: "Totals" }));
  expect(totals.getByText("1,532")).toBeInTheDocument();
  expect(totals.getByText("1,500 answered, 32 failed")).toBeInTheDocument();
  expect(screen.getByText(/95% of the 1,532 example requests spent at most 9 ms in the gateway and at most 1.8 s in total/)).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Code on GitHub" })).toHaveAttribute("href", expect.stringContaining("llm-gateway"));
  await screen.findByText("support-bot");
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
  const button = screen.getByRole("link", { name: "Admin login" });
  expect(button).toHaveAttribute("href", "/admin");
  await userEvent.click(button);
  expect(await screen.findByLabelText("Admin key")).toBeInTheDocument();
});

it("shows the request in the table and nothing that looks like a secret", async () => {
  serve();
  renderPublic();
  const table = within(await screen.findByRole("region", { name: "Recent requests" })).getByRole("table");
  expect(within(table).getByText("support-bot")).toBeInTheDocument();
  expect(within(table).getByText("12 → 34")).toBeInTheDocument();
  expect(within(table).queryByText(/gw_/)).not.toBeInTheDocument();
  expect(table.textContent).not.toMatch(/gw_|sk-|bearer/i);
  expect(screen.queryByRole("button", { name: "Show more" })).not.toBeInTheDocument();
});

it("stays calm when the database is down", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(json({ error: { message: "db down", type: "server", code: "db_unavailable" } }, 503)));
  renderPublic();
  expect(await screen.findByText(/The numbers cannot be read right now/)).toBeInTheDocument();
  expect(screen.getByRole("heading", { level: 1, name: /Every AI call/ })).toBeInTheDocument();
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
  await screen.findByText("support-bot");
  await userEvent.click(screen.getByRole("button", { name: "Run example traffic" }));
  expect(await screen.findByText("45 of 45 sent: 40 answered, 2 failed over, 3 refused")).toBeInTheDocument();
  expect(bodies[0]).toEqual({ previous_run_id: "old-run" });
  expect(localStorage.getItem("gw-demo-run")).toBe("new-run");
  await userEvent.click(screen.getByRole("button", { name: "Run example traffic" }));
  expect(await screen.findByText("Demo limit reached, try again in an hour.")).toBeInTheDocument();
  expect(bodies[1]).toEqual({ previous_run_id: "new-run" });
});

it("says that everything on the page is example traffic", async () => {
  serve();
  renderPublic();
  expect(screen.getByText("example traffic")).toBeInTheDocument();
  expect(screen.getByText(/only visible to me/)).toBeInTheDocument();
  await screen.findByText("support-bot");
});

it("waits for a click when there is no example traffic", async () => {
  const fetchMock = serve();
  const base = fetchMock.getMockImplementation()!;
  fetchMock.mockImplementation(async (url: string) =>
    url.startsWith("/public/summary") ? json({ ...summary, window: { ...summary.window, requests: 0 } }) : base(url),
  );
  renderPublic();
  expect(await screen.findByText(/No traffic in the last 30 minutes/)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Run example traffic" })).toBeEnabled();
  expect(screen.getByRole("region", { name: "Send one request" })).toBeInTheDocument();
  expect(screen.queryByRole("region", { name: "Totals" })).not.toBeInTheDocument();
  expect(fetchMock.mock.calls.some(([url]) => url === "/public/demo")).toBe(false);
});

it("lists the busiest model and names only the refusals that happened", async () => {
  serve();
  renderPublic();
  await screen.findByRole("region", { name: "Totals" });
  expect(within(screen.getByRole("region", { name: "Tokens by model" })).getByText("llama-3")).toBeInTheDocument();
  expect(screen.getByText("Refused in the example traffic: rate limited 7, over daily budget 1.")).toBeInTheDocument();
});

function serveTry(answer: () => Response | Promise<Response>) {
  const fetchMock = serve();
  const base = fetchMock.getMockImplementation()!;
  fetchMock.mockImplementation(async (url: string) => (url === "/public/try" ? answer() : base(url)));
  return fetchMock;
}

it("sends one request and shows the answer, the headers and what happened", async () => {
  const fetchMock = serveTry(async () =>
    json({
      request: { model: "demo-failover" }, status: 200, took_ms: 412,
      headers: { "x-gateway-provider": "sim-b", "x-gateway-failovers": "1" }, body: { model: "sim-small" },
    }),
  );
  renderPublic();
  await userEvent.click(await screen.findByRole("button", { name: "Break a provider" }));
  expect(await screen.findByText(/The first provider failed, so the gateway asked sim-b/)).toBeInTheDocument();
  expect(screen.getByText(/x-gateway-failovers: 1/)).toBeInTheDocument();
  expect(screen.getByText(/"model": "demo-failover"/)).toBeInTheDocument();
  const [, init] = fetchMock.mock.calls.find(([url]) => url === "/public/try")!;
  expect(JSON.parse(String((init as RequestInit).body))).toEqual({ case: "failover" });
});

it("says why a single request was not sent", async () => {
  serveTry(async () => json({ error: { code: "demo_limited", message: "10 single requests per minute, try again soon" } }, 429));
  renderPublic();
  await userEvent.click(await screen.findByRole("button", { name: "Get an answer" }));
  expect(await screen.findByText("10 single requests per minute, try again soon.")).toBeInTheDocument();
});

it("says that the broken provider was skipped once its breaker is open", async () => {
  serveTry(async () =>
    json({ request: { model: "demo-failover" }, status: 200, took_ms: 300, headers: { "x-gateway-provider": "sim-b", "x-gateway-failovers": "0" }, body: {} }),
  );
  renderPublic();
  await userEvent.click(await screen.findByRole("button", { name: "Break a provider" }));
  expect(await screen.findByText(/sim-a was skipped because its circuit breaker is open/)).toBeInTheDocument();
});

const pathOf = () => within(screen.getByRole("list", { name: "The path of the request" })).getAllByRole("listitem").map((li) => li.textContent);

it("explains the path before a request and shows where a refused one stopped", async () => {
  serveTry(async () =>
    json({ request: { model: "demo-fast" }, status: 401, took_ms: 6, headers: { "x-request-id": "demo-1" }, body: { error: { code: "invalid_api_key", message: "invalid API key" } } }),
  );
  renderPublic();
  expect(pathOf()[0]).toContain("Is this a real, active key?");
  await userEvent.click(await screen.findByRole("button", { name: "Use a wrong key" }));
  await screen.findByText(/Refused before any provider was asked/);
  expect(pathOf()).toEqual(["Key: StoppedRefused here.", "Route: SkippedNot reached.", "Limits: SkippedNot reached.", "Provider: SkippedNot reached.", "Answer: StoppedHTTP 401 in 6 ms."]);
});

it("counts down and locks the buttons when the visitor is limited", async () => {
  serveTry(async () =>
    new Response(JSON.stringify({ error: { code: "demo_limited", message: "10 single requests per minute, try again soon" } }), { status: 429, headers: { "Retry-After": "2" } }),
  );
  renderPublic();
  const button = await screen.findByRole("button", { name: "Get an answer" });
  await userEvent.click(button);
  expect(await screen.findByText(/^Try again in [12] s\.$/, { ignore: ".sr-only" })).toBeInTheDocument();
  expect(screen.queryByText(/try again soon/)).not.toBeInTheDocument();
  expect(button).toBeDisabled();
  expect(await screen.findByText("You can try again now.", undefined, { timeout: 4000 })).toBeInTheDocument();
  expect(button).toBeEnabled();
});

it("counts down when the example key itself is limited", async () => {
  serveTry(async () =>
    json({ request: { model: "demo-fast" }, status: 429, took_ms: 5, headers: { "retry-after": "30" }, body: { error: { code: "rate_limit_exceeded" } } }),
  );
  renderPublic();
  await userEvent.click(await screen.findByRole("button", { name: "Get an answer" }));
  expect(await screen.findByText(/The example key is at its limit/)).toHaveTextContent("Try again in 30 s.");
  expect(pathOf()[2]).toContain("No room right now.");
});

it("puts the time the gateway added first, next to the provider's time, and says what was measured", async () => {
  serve();
  renderPublic();
  const speed = within(await screen.findByRole("region", { name: "What the gateway adds to a request" }));
  expect(await speed.findByText("added by the gateway")).toBeInTheDocument();
  expect(speed.getByText("3 ms")).toBeInTheDocument();
  expect(speed.getByText("897 ms")).toBeInTheDocument();
  expect(speed.getByText("Gateway under 1% of the time")).toBeInTheDocument();
  expect(speed.getByText(/The newest example request\. Measured on example traffic with simulated providers/)).toBeInTheDocument();
  expect(speed.getByRole("link", { name: "load tests" })).toHaveAttribute("href", expect.stringContaining("/docs/load-test.md"));
});

it("shows what a limited caller gets, also before there is any traffic", async () => {
  vi.stubGlobal("fetch", vi.fn().mockReturnValue(new Promise(() => {})));
  renderPublic();
  const limits = within(screen.getByRole("region", { name: "Limits" }));
  expect(limits.getByText(/retry-after: <seconds to wait>/)).toBeInTheDocument();
  expect(limits.getByText("429 budget_exceeded")).toBeInTheDocument();
  expect(screen.getByText("Loading the numbers.")).toBeInTheDocument();
});

it("splits the time of the one request when the answer carries it, and leaves it out when not", async () => {
  const answer = { request: { model: "demo-fast" }, status: 200, took_ms: 412, headers: { "x-gateway-provider": "sim-a", "x-gateway-failovers": "0" }, body: {} };
  const answers = [{ ...answer, gateway_ms: 4, provider_ms: 396 }, { ...answer, gateway_ms: null, provider_ms: null }, answer];
  serveTry(async () => json(answers.shift()));
  renderPublic();
  const panel = within(screen.getByRole("region", { name: "Send one request" }));
  const send = async () => {
    await userEvent.click(panel.getByRole("button", { name: "Get an answer" }));
    await panel.findByText("Response in 412 ms");
  };
  await send();
  expect(panel.getByText(/396 ms waiting for the/)).toHaveTextContent("4 ms added by the gateway, 396 ms waiting for the simulated provider. The total also covers the key check and the connection.");
  expect(panel.getByText("Gateway 1% of the time")).toBeInTheDocument();
  await send();
  expect(panel.queryByText(/added by the gateway/)).not.toBeInTheDocument();
  await send();
  expect(panel.queryByText(/added by the gateway/)).not.toBeInTheDocument();
});

it("shows the example key's real limits only when the gateway sends them", async () => {
  const fetchMock = serve();
  const base = fetchMock.getMockImplementation()!;
  const { unmount } = renderPublic();
  await screen.findByRole("region", { name: "Totals" });
  expect(screen.queryByText(/limits of the example key/)).not.toBeInTheDocument();
  unmount();
  fetchMock.mockImplementation(async (url: string) =>
    url.startsWith("/public/summary")
      ? json({ ...summary, limits: { rpm: 41, tpm: 4200, daily_tokens: 43000, user_rpm: null }, try_limits: { per_address_rpm: 7, all_visitors_rpm: 70 } })
      : base(url),
  );
  renderPublic();
  const limits = within(screen.getByRole("region", { name: "Limits" }));
  expect(await limits.findByText("43,000")).toBeInTheDocument();
  expect(limits.getAllByRole("term").map((term) => term.textContent)).toEqual([
    "Requests per minute41", "Requests per minute, per userNo limit", "Tokens per minute4,200", "Tokens per day43,000",
  ]);
  expect(limits.getByText(/7 a minute from one address and 70 from all visitors/)).toBeInTheDocument();
});

it("marks bars with failures by a sign and counts them in the table, not by colour alone", async () => {
  serve();
  const { container } = renderPublic();
  await screen.findByRole("img", { name: /36 in total, 3 failed/ });
  expect(container.querySelectorAll("[data-failed]")).toHaveLength(2);
  await userEvent.click(screen.getByText("Show both charts as a table"));
  expect(screen.getAllByRole("columnheader", { name: "Failed" })).toHaveLength(1);
});

it("shows ten requests first and the rest on request, before asking the server for older ones", async () => {
  const fetchMock = serve();
  const base = fetchMock.getMockImplementation()!;
  const page = (from: number, count: number) => Array.from({ length: count }, (_, index) => ({ ...request, id: from - index }));
  fetchMock.mockImplementation(async (url: string) => {
    if (!url.startsWith("/public/requests")) return base(url);
    return json(url.includes("cursor") ? { data: page(75, 5), next_cursor: null } : { data: page(100, 25), next_cursor: 76 });
  });
  renderPublic();
  const panel = within(await screen.findByRole("region", { name: "Recent requests" }));
  const olderAsked = () => fetchMock.mock.calls.some(([url]) => String(url).includes("cursor"));
  expect(await panel.findByText("10 shown")).toBeInTheDocument();
  await userEvent.click(panel.getByRole("button", { name: "Show more" }));
  expect(panel.getByText("25 shown")).toBeInTheDocument();
  expect(olderAsked()).toBe(false);
  await userEvent.click(panel.getByRole("button", { name: "Show more" }));
  expect(await panel.findByText("30 shown")).toBeInTheDocument();
  expect(panel.queryByRole("button", { name: "Show more" })).not.toBeInTheDocument();
});

it("marks the button that was used and does not call a wrong key the example key", async () => {
  serveTry(async () => json({ request: { model: "demo-fast" }, status: 401, took_ms: 6, headers: {}, body: {} }));
  renderPublic();
  expect(screen.getByText(/\$KEY is the example key/)).toBeInTheDocument();
  await userEvent.click(await screen.findByRole("button", { name: "Use a wrong key" }));
  expect(await screen.findByText("Request (gw_wrong is not a real key)")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Use a wrong key" })).toHaveAttribute("aria-pressed", "true");
});
