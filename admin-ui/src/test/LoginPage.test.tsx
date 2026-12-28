import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import { App } from "../App";
import { MemoryRouter } from "react-router-dom";
import { json, refused } from "./helpers";

afterEach(() => vi.unstubAllGlobals());

const summary = { day: "2026-12-14", requests: 0, prompt_tokens: 0, completion_tokens: 0, failovers: 0, per_minute: [], refused: {}, refused_per_minute: [] };

async function open() {
  render(
    <MemoryRouter initialEntries={["/admin"]}>
      <App />
    </MemoryRouter>,
  );
  await screen.findByLabelText("Admin key");
}

async function submit(key: string) {
  await userEvent.type(screen.getByLabelText("Admin key"), key);
  await userEvent.click(screen.getByRole("button", { name: "Log in" }));
}

it("shows the refusal and stays on the login form", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(refused()));
  await open();
  await submit("wrong");
  expect(await screen.findByText("That admin key was refused.")).toBeInTheDocument();
  expect(screen.queryByText("Overview")).not.toBeInTheDocument();
  expect(screen.getByLabelText("Admin key")).toBeInTheDocument();
});

it("enters the app when the key is accepted", async () => {
  vi.stubGlobal("fetch", vi.fn().mockImplementation(async (url: string) => (url.startsWith("/admin/usage") ? json(summary) : url.startsWith("/admin/requests") ? json({ data: [], next_cursor: null }) : json([]))));
  await open();
  await submit("right");
  await waitFor(() => expect(screen.queryByLabelText("Admin key")).not.toBeInTheDocument());
  expect(await screen.findByRole("heading", { name: "Overview" })).toBeInTheDocument();
});

it("shows the server message for a non-401 error", async () => {
  const body = { error: { message: "database is down", type: "server", code: "internal" } };
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(json(body, 500)));
  await open();
  await submit("any");
  expect(await screen.findByText("database is down")).toBeInTheDocument();
});

it("says the gateway cannot be reached on a network error", async () => {
  vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("failed to fetch")));
  await open();
  await submit("any");
  expect(await screen.findByText("Can't reach the gateway. Check that it is running.")).toBeInTheDocument();
});

it("returns to the login page with a message when a later call is refused", async () => {
  vi.stubGlobal("fetch", vi.fn().mockImplementation(async (url: string) => (url.startsWith("/admin/session") ? json({ ok: true }) : refused())));
  await open();
  await submit("expired");
  expect(await screen.findByText("The gateway refused the admin key. Log in again.")).toBeInTheDocument();
  expect(screen.getByLabelText("Admin key")).toBeInTheDocument();
});

it("shows the page title and the memory-only hint", async () => {
  await open();
  expect(screen.getByRole("heading", { level: 1, name: "LLM Gateway admin" })).toBeInTheDocument();
  expect(screen.getByText("Kept in memory only. Reloading the page logs you out.")).toBeInTheDocument();
});

it("says how long to wait after too many wrong keys and counts down", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  const body = { error: { message: "too many", type: "rate_limit", code: "admin_login_limited" } };
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(JSON.stringify(body), { status: 429, headers: { "Retry-After": "42" } })));
  await open();
  await submit("guess");
  expect(await screen.findByRole("alert")).toHaveTextContent("Too many wrong keys from this address. Try again in 42 s.");
  expect(screen.getByRole("button", { name: "Log in" })).toBeDisabled();
  await act(() => vi.advanceTimersByTimeAsync(2000));
  expect(screen.getByText(/Try again in 4[01] s/, { ignore: ".sr-only" })).toBeInTheDocument();
  vi.useRealTimers();
});

it("explains when the admin API is switched off", async () => {
  const body = { error: { message: "off", type: "admin_disabled", code: "admin_disabled" } };
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(json(body, 503)));
  await open();
  await submit("any");
  expect(await screen.findByText(/The admin API is off. Set ADMIN_KEY to at least 32 characters/)).toBeInTheDocument();
});

it("logs in with the session check, not a database read", async () => {
  const fetchMock = vi.fn().mockResolvedValue(refused());
  vi.stubGlobal("fetch", fetchMock);
  await open();
  await submit("wrong");
  await screen.findByText("That admin key was refused.");
  expect(fetchMock.mock.calls.map(([url]) => url)).toEqual(["/admin/session"]);
});

it("stops polling and cancels what is in flight on logout", async () => {
  const signals: AbortSignal[] = [];
  const fetchMock = vi.fn().mockImplementation((url: string, init: RequestInit) => {
    if (url.startsWith("/admin/session")) return Promise.resolve(json({ ok: true }));
    signals.push(init.signal!);
    return new Promise(() => {});
  });
  vi.stubGlobal("fetch", fetchMock);
  await open();
  await submit("right");
  await screen.findByRole("button", { name: "Log out" });
  await waitFor(() => expect(signals.length).toBeGreaterThan(0));
  await userEvent.click(screen.getByRole("button", { name: "Log out" }));
  expect(screen.getByLabelText("Admin key")).toHaveValue("");
  await waitFor(() => expect(signals.every((signal) => signal.aborted)).toBe(true));
  const calls = fetchMock.mock.calls.length;
  await new Promise((resolve) => setTimeout(resolve, 50));
  expect(fetchMock.mock.calls.length).toBe(calls);
  expect(screen.queryByText(/refused the admin key/)).not.toBeInTheDocument();
});
