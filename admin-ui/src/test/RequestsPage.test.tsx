import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Route, Routes, useLocation } from "react-router-dom";
import { afterEach, expect, it, vi } from "vitest";
import type { UsageRecord } from "../api/types";
import { RequestsPage } from "../pages/RequestsPage";
import { json, renderPage } from "./helpers";

afterEach(() => vi.unstubAllGlobals());

function Location() {
  const location = useLocation();
  return <p data-testid="location">{location.pathname + location.search}</p>;
}

const renderRequests = (path = "/admin/requests") =>
  renderPage(
    <Routes>
      <Route path="/admin/requests" element={<><RequestsPage /><Location /></>} />
      <Route path="/admin/requests/:requestId" element={<><RequestsPage /><Location /></>} />
    </Routes>,
    path,
  );

const row = (id: number, overrides: Partial<UsageRecord> = {}): UsageRecord => ({
  id, request_id: `req-${id}-aaaaaaaaaaaa`, client_request_id: null, key_id: "k1", alias: "small",
  provider: "sasta", model: "m", prompt_tokens: 5, completion_tokens: 7, tokens_estimated: false,
  status: "ok", failovers: 0, ttft_ms: 10, total_ms: 100, gateway_ms: 3,
  created_at: "2026-12-14T10:00:00Z",
  ...overrides,
});

it("loads the next cursor and appends the rows", async () => {
  const urls: string[] = [];
  vi.stubGlobal("fetch", vi.fn().mockImplementation(async (url: string) => {
    urls.push(url);
    if (url.startsWith("/admin/keys")) return json([{ id: "k1", name: "diablo" }]);
    if (url.startsWith("/admin/providers")) return json([]);
    if (url.startsWith("/admin/refusals")) return json({ data: [] });
    if (url.includes("cursor=2")) return json({ data: [row(1)], next_cursor: null });
    return json({ data: [row(3), row(2)], next_cursor: 2 });
  }));
  renderRequests();

  await screen.findByRole("button", { name: /open request req-3-aaaaaaaaaaaa/ });
  expect(screen.getAllByRole("row")).toHaveLength(3);
  expect(screen.getAllByText("diablo").length).toBeGreaterThan(0);

  await userEvent.click(screen.getByRole("button", { name: "Load more" }));
  await screen.findByRole("button", { name: /open request req-1-aaaaaaaaaaaa/ });
  expect(screen.getAllByRole("row")).toHaveLength(4);
  expect(urls.some((u) => u.includes("cursor=2"))).toBe(true);
  expect(screen.queryByRole("button", { name: "Load more" })).not.toBeInTheDocument();

  expect(screen.getByText(/Live updates are paused/)).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "Back to latest" }));
  await waitFor(() => expect(screen.getAllByRole("row")).toHaveLength(3));
  expect(screen.queryByText(/Live updates are paused/)).not.toBeInTheDocument();
});

it("shows the curl line to send a first request", async () => {
  vi.stubGlobal("fetch", vi.fn().mockImplementation(async (url: string) =>
    url.startsWith("/admin/requests") ? json({ data: [], next_cursor: null }) : json([]),
  ));
  renderRequests();
  expect(await screen.findByText(/v1\/chat\/completions/)).toBeInTheDocument();
});

it("shows every field of a row in the side panel", async () => {
  vi.stubGlobal("fetch", vi.fn().mockImplementation(async (url: string) => {
    if (url.startsWith("/admin/requests")) return json({ data: [row(1, { status: "upstream_timeout" })], next_cursor: null });
    return json([]);
  }));
  renderRequests();
  await userEvent.click(await screen.findByRole("button", { name: /open request req-1-aaaaaaaaaaaa/ }));
  const panel = screen.getByRole("dialog", { name: "Request" });
  expect(within(panel).getByText("req-1-aaaaaaaaaaaa")).toBeInTheDocument();
  expect(within(panel).getByText("Timed out")).toBeInTheDocument();
  expect(within(panel).getByText("Routing")).toBeInTheDocument();
  expect(within(panel).getByText("Tokens")).toBeInTheDocument();
  expect(within(panel).getByText("Timing")).toBeInTheDocument();
  expect(within(panel).getByText("Overhead")).toBeInTheDocument();
});

it("says so when there are no requests", async () => {
  vi.stubGlobal("fetch", vi.fn().mockImplementation(async (url: string) =>
    url.startsWith("/admin/requests") ? json({ data: [], next_cursor: null }) : json([]),
  ));
  renderRequests();
  expect(await screen.findByText("No requests yet. Send one:")).toBeInTheDocument();
});

it("keeps the rows and says so inline when Load more fails", async () => {
  vi.stubGlobal("fetch", vi.fn().mockImplementation(async (url: string) => {
    if (url.startsWith("/admin/keys") || url.startsWith("/admin/providers")) return json([]);
    if (url.startsWith("/admin/refusals")) return json({ data: [] });
    if (url.includes("cursor=2")) return json({ error: { message: "page unavailable", type: "x", code: "boom" } }, 500);
    return json({ data: [row(3), row(2)], next_cursor: 2 });
  }));
  renderRequests();
  await screen.findByRole("button", { name: /open request req-3-aaaaaaaaaaaa/ });
  await userEvent.click(screen.getByRole("button", { name: "Load more" }));
  expect(await screen.findByText(/Couldn't load more: page unavailable/)).toBeInTheDocument();
  expect(screen.getByRole("alert")).toHaveTextContent(/Couldn't load more/);
  expect(screen.getByRole("button", { name: /open request req-3-aaaaaaaaaaaa/ })).toBeInTheDocument();
});

it("offers a retry when the first load fails", async () => {
  let calls = 0;
  vi.stubGlobal("fetch", vi.fn().mockImplementation(async (url: string) => {
    if (!url.startsWith("/admin/requests")) return json([]);
    calls += 1;
    return calls === 1
      ? json({ error: { message: "temporarily down", type: "x", code: "boom" } }, 503)
      : json({ data: [row(1)], next_cursor: null });
  }));
  renderRequests();
  expect(await screen.findByRole("alert")).toHaveTextContent("temporarily down");
  await userEvent.click(screen.getByRole("button", { name: "Retry" }));
  expect(await screen.findByRole("button", { name: /open request req-1-aaaaaaaaaaaa/ })).toBeInTheDocument();
});

it("closes the side panel with Escape and returns focus to the row", async () => {
  vi.stubGlobal("fetch", vi.fn().mockImplementation(async (url: string) =>
    url.startsWith("/admin/requests") ? json({ data: [row(1)], next_cursor: null }) : json([]),
  ));
  renderRequests();
  const opener = await screen.findByRole("button", { name: /open request req-1/ });
  opener.focus();
  await userEvent.keyboard("{Enter}");
  expect(screen.getByRole("dialog", { name: "Request" })).toHaveFocus();
  await userEvent.keyboard("{Escape}");
  expect(screen.queryByRole("dialog", { name: "Request" })).not.toBeInTheDocument();
  expect(opener).toHaveFocus();
});

it("says there are no requests yet when the list is empty", async () => {
  vi.stubGlobal("fetch", vi.fn().mockImplementation(async (url: string) => {
    if (url.startsWith("/admin/requests")) return json({ data: [], next_cursor: null });
    return json([]);
  }));
  renderRequests();
  expect(await screen.findByText("No requests yet. Send one:")).toBeInTheDocument();
  expect(screen.queryByRole("table")).not.toBeInTheDocument();
});

it("shows statuses in words, failovers next to the provider, and a dash for no provider", async () => {
  const data = [
    row(1, { status: "ok", provider: "mock" }),
    row(2, { status: "upstream_error", provider: "mock" }),
    row(3, { status: "ok", provider: "mock-b", failovers: 1 }),
    row(4, { status: "client_cancelled", provider: null, prompt_tokens: 0, completion_tokens: 0 }),
  ];
  vi.stubGlobal("fetch", vi.fn().mockImplementation(async (url: string) => {
    if (url.startsWith("/admin/requests")) return json({ data, next_cursor: null });
    return json([]);
  }));
  renderRequests();

  await screen.findByRole("button", { name: /open request req-1-aaaaaaaaaaaa/ });
  const rowFor = (id: string) => screen.getByRole("button", { name: new RegExp(`open request ${id}`) }).closest("tr")!;

  expect(within(rowFor("req-1-aaaaaaaaaaaa")).getByText("Ok")).toBeInTheDocument();
  expect(within(rowFor("req-2-aaaaaaaaaaaa")).getByText("Upstream error")).toBeInTheDocument();

  const failoverRow = rowFor("req-3-aaaaaaaaaaaa");
  expect(within(failoverRow).getByText("mock-b")).toBeInTheDocument();
  expect(within(failoverRow).getByText("Failover 1")).toBeInTheDocument();

  const cancelledRow = rowFor("req-4-aaaaaaaaaaaa");
  expect(within(cancelledRow).getByText("Cancelled")).toBeInTheDocument();
  expect(within(cancelledRow).getByText("–")).toBeInTheDocument();

  const statusFilter = screen.getByLabelText("Status");
  expect(within(statusFilter).getByRole("option", { name: "Timed out" })).toHaveValue("upstream_timeout");
  expect(screen.getByLabelText("Only failovers")).toBeInTheDocument();
});

it("opens the panel from a pasted link and fetches the request", async () => {
  const urls: string[] = [];
  vi.stubGlobal("fetch", vi.fn().mockImplementation(async (url: string) => {
    urls.push(url);
    if (url === "/admin/requests/gw_abc") return json(row(9, { request_id: "gw_abc", client_request_id: "client-xyz" }));
    if (url.startsWith("/admin/requests")) return json({ data: [row(1)], next_cursor: null });
    return json([]);
  }));
  renderRequests("/admin/requests/gw_abc");
  const panel = await screen.findByRole("dialog", { name: "Request" });
  expect(await within(panel).findByText("client-xyz")).toBeInTheDocument();
  expect(urls).toContain("/admin/requests/gw_abc");
});

it("goes back to the list and closes the panel on Escape", async () => {
  vi.stubGlobal("fetch", vi.fn().mockImplementation(async (url: string) => {
    if (url === "/admin/requests/gw_abc") return json(row(9, { request_id: "gw_abc" }));
    if (url.startsWith("/admin/requests")) return json({ data: [row(1)], next_cursor: null });
    return json([]);
  }));
  renderRequests("/admin/requests/gw_abc");
  await screen.findByRole("dialog", { name: "Request" });
  await userEvent.keyboard("{Escape}");
  expect(screen.queryByRole("dialog", { name: "Request" })).not.toBeInTheDocument();
});

it("shows a not found message for an unknown request", async () => {
  vi.stubGlobal("fetch", vi.fn().mockImplementation(async (url: string) => {
    if (url === "/admin/requests/nope") return json({ error: { message: "not found", type: "x", code: "not_found" } }, 404);
    if (url.startsWith("/admin/requests")) return json({ data: [row(1)], next_cursor: null });
    return json([]);
  }));
  renderRequests("/admin/requests/nope");
  const panel = await screen.findByRole("dialog", { name: "Request" });
  expect(await within(panel).findByText(/No request with id nope\./)).toBeInTheDocument();
  expect(within(panel).getByRole("link", { name: "Back to requests" })).toHaveAttribute("href", "/admin/requests");
});

it("reads its filters from the URL and writes changes back, keeping them across the panel", async () => {
  const urls: string[] = [];
  vi.stubGlobal("fetch", vi.fn().mockImplementation(async (url: string) => {
    urls.push(url);
    if (url.startsWith("/admin/requests")) return json({ data: [row(1)], next_cursor: null });
    if (url.startsWith("/admin/refusals")) return json({ data: [] });
    if (url.startsWith("/admin/keys")) return json([{ id: "k1", name: "diablo" }]);
    return json([]);
  }));
  renderRequests("/admin/requests?status=upstream_error&reason=rate_limited");
  await screen.findByRole("button", { name: /open request req-1/ });
  expect(screen.getByLabelText("Status")).toHaveValue("upstream_error");
  expect(screen.getByLabelText("Reason")).toHaveValue("rate_limited");
  expect(urls.some((u) => u.startsWith("/admin/requests?status=upstream_error"))).toBe(true);
  expect(urls.some((u) => u.includes("/admin/refusals?status=rate_limited"))).toBe(true);

  await userEvent.click(screen.getByLabelText("Only failovers"));
  await waitFor(() => expect(screen.getByTestId("location")).toHaveTextContent("failovers_gt0=true"));
  expect(screen.getByTestId("location")).toHaveTextContent("status=upstream_error");

  await userEvent.click(screen.getByRole("button", { name: /open request req-1/ }));
  expect(screen.getByTestId("location").textContent).toMatch(/^\/admin\/requests\/req-1-a+\?.*status=upstream_error/);
  await userEvent.keyboard("{Escape}");
  expect(screen.getByTestId("location").textContent).toMatch(/^\/admin\/requests\?.*failovers_gt0=true/);
  expect(screen.getByTestId("location").textContent).not.toMatch(/key/i);
});
