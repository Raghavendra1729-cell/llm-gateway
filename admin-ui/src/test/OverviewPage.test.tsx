import { screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { Provider } from "../api/types";
import { curlExample } from "../lib/curlExample";
import { OverviewPage } from "../pages/OverviewPage";
import { json, renderPage } from "./helpers";

afterEach(() => vi.unstubAllGlobals());

const empty = { day: "2026-12-14", requests: 0, prompt_tokens: 0, completion_tokens: 0, failovers: 0, per_minute: [] };

const provider: Provider = {
  name: "sasta", state: "up", breaker: "closed", consecutive_failures: 0, since: null,
  last_latency_ms: 2500, last_seen: new Date().toISOString(), enabled: true, health_check: true, events: [],
};

const record = {
  id: 1, request_id: "req-1", client_request_id: null, key_id: "k1", alias: "chat", provider: "sasta", model: "m",
  prompt_tokens: 1, completion_tokens: 5, tokens_estimated: false, status: "ok", failovers: 0, ttft_ms: 10,
  total_ms: 900, gateway_ms: 3, created_at: "2026-12-14T10:00:00Z",
};

function serve(summary: unknown, providers: Provider[], records: unknown[] = []) {
  vi.stubGlobal(
    "fetch",
    vi.fn().mockImplementation(async (url: string) => {
      if (url.startsWith("/admin/usage")) return json(summary);
      if (url.startsWith("/admin/requests")) return json({ data: records, next_cursor: null });
      if (url.startsWith("/admin/keys")) return json([{ id: "k1", name: "web app" }]);
      return json(providers);
    }),
  );
}

it("says plainly that there is no traffic yet", async () => {
  serve(empty, [provider]);
  renderPage(<OverviewPage />);
  expect(await screen.findByText("No requests yet. Send one:")).toBeInTheDocument();
  expect(screen.getByText(curlExample())).toBeInTheDocument();
  expect(curlExample()).toContain(`${window.location.origin}/v1/chat/completions`);
  expect(screen.getByText("sasta")).toBeInTheDocument();
  expect(screen.getByRole("img", { name: "No requests in the last 60 minutes" })).toBeInTheDocument();
  expect(screen.getAllByText("0").length).toBeGreaterThanOrEqual(3);
});

it("shows the day's figures and the latest requests", async () => {
  serve({ ...empty, requests: 1532, prompt_tokens: 41002, completion_tokens: 7208, failovers: 2 }, [provider], [record]);
  renderPage(<OverviewPage />);
  expect(await screen.findByText("1,532")).toBeInTheDocument();
  expect(screen.getByText("48,210")).toBeInTheDocument();
  expect(screen.getByText("41,002 in, 7,208 out")).toBeInTheDocument();
  expect(await screen.findByText("web app")).toBeInTheDocument();
  expect(screen.getByText("1 → 5")).toBeInTheDocument();
});

it("leaves out the refused figure when the backend does not send it", async () => {
  serve(empty, [provider]);
  renderPage(<OverviewPage />);
  await screen.findByText("sasta");
  expect(screen.queryByText("refused")).not.toBeInTheDocument();
});

it("shows refusals in words when present", async () => {
  serve({ ...empty, requests: 10, refused: { rate_limited: 4, budget_exceeded: 1 } }, [provider]);
  renderPage(<OverviewPage />);
  expect(await screen.findByText("refused")).toBeInTheDocument();
  expect(screen.getByText("5")).toBeInTheDocument();
  expect(screen.getByText("Rate limited: 4")).toBeInTheDocument();
  expect(screen.getByText("Over daily budget: 1")).toBeInTheDocument();
});

it("shows one alert when the API cannot be reached", async () => {
  vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("failed to fetch")));
  renderPage(<OverviewPage />);
  expect(await screen.findAllByRole("alert")).toHaveLength(1);
  expect(screen.getByRole("alert")).toHaveTextContent("Can't reach the gateway. Check that it is running.");
});
