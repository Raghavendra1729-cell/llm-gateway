import { QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, expect, it, vi } from "vitest";
// The app loads these pages on demand. Compiled up front, no test has to wait for them.
import "../AdminApp";
import { App } from "../App";
import type { PublicPage, TryResult } from "../api/public";
import { createQueryClient } from "../api/queryClient";
import { AdminKeyProvider } from "../auth/AdminKeyContext";
import { PublicDashboard } from "../pages/PublicDashboard";
import { exampleRequest, exampleRun, json } from "./helpers";

afterEach(() => {
  vi.unstubAllGlobals();
});

const examplePage = (fields: Partial<PublicPage> = {}): PublicPage => ({
  generated_at: "2026-12-29T13:00:26Z",
  run: exampleRun({
    refused_at: [2.1, 2.3, 9.9],
    requests: [
      exampleRequest({ n: 3, app: "support-bot", created_at: "2026-12-29T10:00:21Z", provider: "sim-b", failovers: 1, total_ms: 1800, gateway_ms: 2 }),
      exampleRequest({ n: 2, status: "upstream_error", created_at: "2026-12-29T10:00:09Z", completion_tokens: 0 }),
      exampleRequest({ n: 1, model: "sim-xl", prompt_tokens: 5_000 }),
      exampleRequest(),
    ],
  }),
  providers: [{ name: "sim-a", breaker: "closed" }, { name: "sim-b", breaker: "closed" }],
  events: [{ provider: "sim-a", event: "breaker_open", created_at: "2026-12-29T11:00:00Z" }],
  limits: { rpm: 200, tpm: 200_000, daily_tokens: 500_000, user_rpm: 6 },
  try_limits: { per_address_rpm: 10, all_visitors_rpm: 60 },
  ...fields,
});

const demoLimited = (message: string, headers = {}) =>
  new Response(JSON.stringify({ error: { code: "demo_limited", message } }), { status: 429, headers });

type Answers = { page?: () => PublicPage | Response; demo?: () => Response; try?: () => Response };

function serve(answers: Answers = {}) {
  const fetchMock = vi.fn<(url: string, init?: RequestInit) => Promise<Response>>(async (url) => {
    if (url === "/public/page") {
      const answer = answers.page?.() ?? examplePage();
      return answer instanceof Response ? answer : json(answer);
    }
    if (url === "/public/demo" && answers.demo) return answers.demo();
    if (url === "/public/try" && answers.try) return answers.try();
    return json({}, 404);
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

function renderPublic() {
  return render(
    <AdminKeyProvider>
      <QueryClientProvider client={createQueryClient(() => {})}>
        <MemoryRouter>
          <PublicDashboard />
        </MemoryRouter>
      </QueryClientProvider>
    </AdminKeyProvider>,
  );
}

const example = () => within(screen.getByRole("region", { name: "Example traffic" }));
const runButton = () => screen.findByRole("button", { name: "Run example traffic" });

it("shows the last run with its totals and says when it was", async () => {
  serve();
  renderPublic();
  const totals = within(await screen.findByRole("region", { name: "Totals" }));
  expect(totals.getByText("7")).toBeInTheDocument();
  expect(totals.getByText("3 answered, 3 refused, 1 failed")).toBeInTheDocument();
  expect(totals.getByText("5,036 read, 102 written")).toBeInTheDocument();
  expect(example().getByText("Last run")).toHaveTextContent("Last run 3 hours ago");
  expect(example().queryByText("Live")).not.toBeInTheDocument();
  expect(await runButton()).not.toHaveAttribute("aria-disabled");
});

it("asks only the public API and never sends an admin header", async () => {
  const fetchMock = serve();
  renderPublic();
  await screen.findByRole("region", { name: "Totals" });
  expect(fetchMock).toHaveBeenCalled();
  for (const [url, init] of fetchMock.mock.calls) {
    expect(url).toMatch(/^\/public\//);
    expect(JSON.stringify(init?.headers ?? {}).toLowerCase()).not.toContain("admin");
  }
});

it("follows a run that is going, also when another visitor started it", async () => {
  const going = exampleRun({ live: true, finished_at: null, refused_at: [2.1], requests: [exampleRequest({ n: 1 }), exampleRequest()] });
  serve({ page: () => examplePage({ run: going }) });
  renderPublic();
  expect(await screen.findByText("Live")).toBeInTheDocument();
  expect(example().getByText("3 of 45 done")).toBeInTheDocument();
  expect(example().queryByText(/Last run/)).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Sending example traffic" })).toHaveAttribute("aria-disabled", "true");
});

it("starts a run and shows it from its first second", async () => {
  let run = exampleRun();
  const fetchMock = serve({
    page: () => examplePage({ run }),
    demo: () => {
      run = exampleRun({ live: true, finished_at: null, requests: [] });
      return json(run);
    },
  });
  renderPublic();
  await userEvent.click(await runButton());
  expect(await screen.findByText("0 of 45 done")).toBeInTheDocument();
  expect(screen.getByText("The first requests are on their way.")).toBeInTheDocument();
  expect(fetchMock.mock.calls.find(([url]) => url === "/public/demo")![1]).toMatchObject({ method: "POST" });
});

it("sends one request for a double click, and the button keeps the keyboard focus while it waits", async () => {
  let answer: (response: Response) => void = () => {};
  const fetchMock = vi.fn((url: string) => (url === "/public/try" ? new Promise<Response>((resolve) => (answer = resolve)) : Promise.resolve(json(examplePage()))));
  vi.stubGlobal("fetch", fetchMock);
  renderPublic();
  const button = screen.getByRole("button", { name: "Get an answer" });
  await userEvent.dblClick(button);
  expect(button).toHaveAttribute("aria-disabled", "true");
  expect(button).toBeEnabled();
  expect(button).toHaveFocus();
  expect(fetchMock.mock.calls.filter(([url]) => url === "/public/try")).toHaveLength(1);
  answer(json(tryResult()));
  await waitFor(() => expect(button).not.toHaveAttribute("aria-disabled"));
});

it("says how long to wait when a visitor starts a second run too early", async () => {
  serve({ demo: () => demoLimited("one run per minute from your address, try again soon", { "Retry-After": "34" }) });
  renderPublic();
  await userEvent.click(await runButton());
  expect(await screen.findByText(/One run per minute from your address\./)).toHaveTextContent("Try again in 34 s.");
  expect(await runButton()).toHaveAttribute("aria-disabled", "true");
});

it("says so when the network is gone, and lets the visitor try again", async () => {
  serve();
  renderPublic();
  await screen.findByRole("region", { name: "Totals" });
  vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
  const online = vi.spyOn(navigator, "onLine", "get").mockReturnValue(false);
  await userEvent.click(await runButton());
  expect(await screen.findByText("The gateway could not be reached. Check your connection and try again.")).toBeInTheDocument();
  expect(await runButton()).not.toHaveAttribute("aria-disabled");
  online.mockRestore();
});

it("invites the visitor when there is no run yet", async () => {
  serve({ page: () => examplePage({ run: null }) });
  renderPublic();
  expect(await screen.findByText(/There is no run yet\. Press the button/)).toBeInTheDocument();
  expect(await runButton()).not.toHaveAttribute("aria-disabled");
  expect(screen.queryByRole("region", { name: "Totals" })).not.toBeInTheDocument();
});

it("has no button on a gateway without an example key", async () => {
  serve({ page: () => examplePage({ run: null, limits: null }) });
  renderPublic();
  expect(await screen.findByText("The example traffic is switched off on this gateway.")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Run example traffic" })).not.toBeInTheDocument();
  expect(screen.queryByText(/limits of the example key/)).not.toBeInTheDocument();
});

it("says once that the numbers cannot be read when the database is down", async () => {
  serve({ page: () => json({ error: { message: "db down", type: "server", code: "stats_unavailable" } }, 503) });
  renderPublic();
  expect(await screen.findByText(/The numbers cannot be read right now/)).toBeInTheDocument();
  expect(screen.queryByText("Loading the last run.")).not.toBeInTheDocument();
  expect(screen.getByRole("heading", { level: 1, name: /Every AI call/ })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Get an answer" })).not.toHaveAttribute("aria-disabled");
});

it("keeps the last numbers on the page when a later read fails", async () => {
  const answers = [examplePage(), json({}, 503)];
  serve({ page: () => answers.shift() ?? json({}, 503), demo: () => json(exampleRun()) });
  renderPublic();
  await userEvent.click(await runButton());
  expect(await screen.findByText(/The numbers cannot be read right now/)).toBeInTheDocument();
  expect(screen.getByRole("region", { name: "Totals" })).toBeInTheDocument();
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

it("puts the time the gateway added first, next to the provider's time", async () => {
  serve();
  renderPublic();
  const speed = within(await screen.findByRole("region", { name: "What the gateway adds to a request" }));
  expect(speed.getByText("added by the gateway").parentElement).toHaveTextContent("3 ms");
  expect(speed.getByText("waiting for the provider").parentElement).toHaveTextContent("897 ms");
  expect(speed.getByText("Median of the 4 requests that reached a simulated provider.")).toBeInTheDocument();
  expect(speed.getByText(/The clock starts after the key check and counts whole milliseconds/)).toBeInTheDocument();
});

it("names the 95% value only when there are enough requests", async () => {
  const requests = Array.from({ length: 20 }, (_, n) => exampleRequest({ n, total_ms: 100 * (n + 1) }));
  serve({ page: () => examplePage({ run: exampleRun({ requests }) }) });
  renderPublic();
  expect(await screen.findByText("95% of the 20 requests spent at most 3 ms in the gateway and at most 1.9 s in total.")).toBeVisible();
});

it("shows what each provider did in the run, and warns when a breaker is open", async () => {
  serve({ page: () => examplePage({ providers: [{ name: "sim-a", breaker: "open" }, { name: "sim-b", breaker: "closed" }] }) });
  renderPublic();
  const panel = await screen.findByRole("region", { name: "Simulated providers" });
  const [a, b] = within(panel).getAllByRole("listitem");
  expect(a).toHaveTextContent("sim-aBreaker open2 answered, 2 failed, median 900 ms");
  expect(b).toHaveTextContent("sim-bbreaker closed1 answered, 0 failed, median 1.8 s");
  expect(panel).toHaveTextContent("sim-a: breaker opened2 hours ago");
});

it("lists the models by tokens, the largest first", async () => {
  serve();
  renderPublic();
  const models = within(await screen.findByRole("region", { name: "Tokens by model" }));
  expect(models.getAllByRole("listitem").map((item) => item.textContent)).toEqual(["sim-xl5,034", "sim-small104"]);
});

it("draws a mark for every request, and gives a failed one its own sign", async () => {
  serve();
  renderPublic();
  expect(await screen.findByRole("img", { name: "Requests in every 2 seconds of the run: 3 answered, 3 refused, 1 failed in all" })).toBeInTheDocument();
  const times = screen.getByRole("img", { name: /The time of every request/ });
  expect(within(times).getAllByText("×")).toHaveLength(1);
  await userEvent.click(screen.getByText("Show both charts as a table"));
  const rows = within(screen.getAllByRole("table")[0]!).getAllByRole("row").map((row) => row.textContent);
  expect(rows).toEqual([
    "SecondsAnsweredRefusedFailedMedian time", "2 to 4 s020–", "4 to 6 s200900 ms", "8 to 10 s011900 ms", "20 to 22 s1001.8 s",
  ]);
});

it("shows ten requests first, then all of them, and nothing that looks like a secret", async () => {
  const requests = Array.from({ length: 41 }, (_, n) => exampleRequest({ n: 40 - n }));
  serve({ page: () => examplePage({ run: exampleRun({ requests }) }) });
  renderPublic();
  const panel = within(await screen.findByRole("region", { name: "Requests of this run" }));
  const rows = () => within(panel.getByRole("table")).getAllByRole("row").length - 1;
  expect(rows()).toBe(10);
  expect(panel.getAllByRole("row")[1]).toHaveTextContent("5.0 ssearchdemo-fastsim-aOk12 → 34–3 ms900 ms");
  expect(panel.getByRole("table").textContent).not.toMatch(/gw_|sk-|bearer/i);
  await userEvent.click(panel.getByRole("button", { name: "Show all 41" }));
  expect(rows()).toBe(41);
  await userEvent.click(panel.getByRole("button", { name: "Show only the newest 10" }));
  expect(rows()).toBe(10);
});

it("shows the limits of the example key next to what a limited caller gets", async () => {
  serve({ page: () => examplePage({ limits: { rpm: 41, tpm: 4200, daily_tokens: 43000, user_rpm: null }, try_limits: { per_address_rpm: 7, all_visitors_rpm: 70 } }) });
  renderPublic();
  const limits = within(screen.getByRole("region", { name: "Limits" }));
  expect(limits.getByText(/retry-after: <seconds to wait>/)).toBeInTheDocument();
  expect(limits.getByText("429 budget_exceeded")).toBeInTheDocument();
  expect(await limits.findByText("43,000")).toBeInTheDocument();
  expect(limits.getAllByRole("term").map((term) => term.textContent)).toEqual([
    "Requests per minute41", "Requests per minute, per userNo limit", "Tokens per minute4,200", "Tokens per day43,000",
  ]);
  expect(limits.getByText(/7 a minute from one address and 70 from all visitors/)).toBeInTheDocument();
});

const tryResult = (fields: Partial<TryResult> = {}): TryResult => ({
  request: { model: "demo-fast" }, status: 200, took_ms: 412, gateway_ms: null, provider_ms: null,
  headers: { "x-gateway-provider": "sim-a", "x-gateway-failovers": "0" }, body: {}, ...fields,
});

const send = async (label: string) => userEvent.click(await screen.findByRole("button", { name: label }));
const pathOf = () => within(screen.getByRole("list", { name: "The path of the request" })).getAllByRole("listitem").map((li) => li.textContent);

it("sends one request and shows the answer, the headers and what happened", async () => {
  const result = tryResult({
    request: { model: "demo-failover" }, headers: { "x-gateway-provider": "sim-b", "x-gateway-failovers": "1" }, body: { model: "sim-small" },
  });
  const fetchMock = serve({ try: () => json(result) });
  renderPublic();
  await send("Break a provider");
  expect(await screen.findByText(/The first provider failed, so the gateway asked sim-b/)).toBeInTheDocument();
  expect(screen.getByText(/x-gateway-failovers: 1/)).toBeInTheDocument();
  expect(screen.getByText(/"model": "demo-failover"/)).toBeInTheDocument();
  const [, init] = fetchMock.mock.calls.find(([url]) => url === "/public/try")!;
  expect(JSON.parse(String(init?.body))).toEqual({ case: "failover" });
});

it("says why a single request was not sent", async () => {
  serve({ try: () => demoLimited("10 single requests per minute, try again soon") });
  renderPublic();
  await send("Get an answer");
  expect(await screen.findByText("10 single requests per minute, try again soon.")).toBeInTheDocument();
});

it("says that the broken provider was skipped once its breaker is open", async () => {
  serve({ try: () => json(tryResult({ request: { model: "demo-failover" }, headers: { "x-gateway-provider": "sim-b", "x-gateway-failovers": "0" } })) });
  renderPublic();
  await send("Break a provider");
  expect(await screen.findByText(/sim-a was skipped because its circuit breaker is open/)).toBeInTheDocument();
});

it("explains the path before a request and shows where a refused one stopped", async () => {
  serve({ try: () => json(tryResult({ status: 401, took_ms: 6, headers: { "x-request-id": "demo-1" }, body: { error: { code: "invalid_api_key" } } })) });
  renderPublic();
  expect(pathOf()[0]).toContain("Is this a real, active key?");
  await send("Use a wrong key");
  await screen.findByText(/Refused before any provider was asked/);
  expect(pathOf()).toEqual(["Key: StoppedRefused here.", "Route: SkippedNot reached.", "Limits: SkippedNot reached.", "Provider: SkippedNot reached.", "Answer: StoppedHTTP 401 in 6 ms."]);
});

it("counts down and locks the buttons when the visitor is limited", async () => {
  serve({ try: () => demoLimited("10 single requests per minute, try again soon", { "Retry-After": "2" }) });
  renderPublic();
  const button = await screen.findByRole("button", { name: "Get an answer" });
  await userEvent.click(button);
  expect(await screen.findByText(/^Try again in [12] s\.$/, { ignore: ".sr-only" })).toBeInTheDocument();
  expect(screen.queryByText(/try again soon/)).not.toBeInTheDocument();
  expect(button).toHaveAttribute("aria-disabled", "true");
  expect(await screen.findByText("You can try again now.", undefined, { timeout: 4000 })).toBeInTheDocument();
  expect(button).not.toHaveAttribute("aria-disabled");
});

it("counts down when the example key itself is limited", async () => {
  serve({ try: () => json(tryResult({ status: 429, headers: { "retry-after": "30" }, body: { error: { code: "rate_limit_exceeded" } } })) });
  renderPublic();
  await send("Get an answer");
  expect(await screen.findByText(/The example key is at its limit/)).toHaveTextContent("Try again in 30 s.");
  expect(pathOf()[2]).toContain("No room right now.");
});

it("splits the time of the one request when the answer carries it, and leaves it out when not", async () => {
  const results = [tryResult({ gateway_ms: 4, provider_ms: 396 }), tryResult()];
  serve({ try: () => json(results.shift()) });
  renderPublic();
  const panel = within(screen.getByRole("region", { name: "Send one request" }));
  await send("Get an answer");
  expect(await panel.findByText(/396 ms waiting for the/)).toHaveTextContent("4 ms added by the gateway, 396 ms waiting for the simulated provider. The total also covers the key check and the connection.");
  expect(panel.getByText("Gateway 1% of the time")).toBeInTheDocument();
  await send("Get an answer");
  await waitFor(() => expect(panel.queryByText(/added by the gateway/)).not.toBeInTheDocument());
});

it("marks the button that was used and does not call a wrong key the example key", async () => {
  serve({ try: () => json(tryResult({ status: 401, headers: {} })) });
  renderPublic();
  expect(screen.getByText(/\$KEY is the example key/)).toBeInTheDocument();
  await send("Use a wrong key");
  expect(await screen.findByText("Request (gw_wrong is not a real key)")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Use a wrong key" })).toHaveAttribute("aria-pressed", "true");
});
