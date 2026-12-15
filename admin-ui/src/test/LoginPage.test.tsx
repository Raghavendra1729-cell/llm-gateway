import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import { App } from "../App";
import { MemoryRouter } from "react-router-dom";
import { json, refused } from "./helpers";

afterEach(() => vi.unstubAllGlobals());

const summary = { day: "2026-12-14", requests: 0, prompt_tokens: 0, completion_tokens: 0, failovers: 0, per_minute: [] };

function open() {
  render(
    <MemoryRouter>
      <App />
    </MemoryRouter>,
  );
}

async function submit(key: string) {
  await userEvent.type(screen.getByLabelText("Admin key"), key);
  await userEvent.click(screen.getByRole("button", { name: "Log in" }));
}

it("shows the refusal and stays on the login form", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(refused()));
  open();
  await submit("wrong");
  expect(await screen.findByText("That admin key was refused.")).toBeInTheDocument();
  expect(screen.queryByText("Overview")).not.toBeInTheDocument();
  expect(screen.getByLabelText("Admin key")).toBeInTheDocument();
});

it("enters the app when the key is accepted", async () => {
  vi.stubGlobal("fetch", vi.fn().mockImplementation(async (url: string) => (url.startsWith("/admin/usage") ? json(summary) : url.startsWith("/admin/requests") ? json({ data: [], next_cursor: null }) : json([]))));
  open();
  await submit("right");
  await waitFor(() => expect(screen.queryByLabelText("Admin key")).not.toBeInTheDocument());
  expect(await screen.findByRole("heading", { name: "Overview" })).toBeInTheDocument();
});

it("shows the server message for a non-401 error", async () => {
  const body = { error: { message: "database is down", type: "server", code: "internal" } };
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(json(body, 500)));
  open();
  await submit("any");
  expect(await screen.findByText("database is down")).toBeInTheDocument();
});

it("says the gateway cannot be reached on a network error", async () => {
  vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("failed to fetch")));
  open();
  await submit("any");
  expect(await screen.findByText("Cannot reach the gateway API")).toBeInTheDocument();
});

it("returns to the login page with a message when a later call is refused", async () => {
  vi.stubGlobal("fetch", vi.fn().mockImplementation(async (url: string) => (url.startsWith("/admin/keys") ? json([]) : refused())));
  open();
  await submit("expired");
  expect(await screen.findByText("The gateway refused the admin key. Log in again.")).toBeInTheDocument();
  expect(screen.getByLabelText("Admin key")).toBeInTheDocument();
});

it("shows the page title and the memory-only hint", () => {
  open();
  expect(screen.getByRole("heading", { level: 1, name: "Gateway" })).toBeInTheDocument();
  expect(screen.getByText("Kept in memory only. Reloading the page logs you out.")).toBeInTheDocument();
});
