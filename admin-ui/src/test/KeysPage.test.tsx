import { act, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Route, Routes, useLocation } from "react-router-dom";
import { afterEach, expect, it, vi } from "vitest";
import { POLL_MS } from "../api/queryClient";
import { KeysPage } from "../pages/KeysPage";
import { json, renderPage } from "./helpers";

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

function Location() {
  const location = useLocation();
  return <p data-testid="location">{location.pathname + location.search}</p>;
}

const created = {
  id: "k1", name: "diablo", key_prefix: "gw_abcd", rpm_limit: 60, tpm_limit: 20000,
  daily_tokens: 200000, user_rpm_limit: null, active: true, created_at: "2026-12-14T10:00:00Z",
  tokens_used_today: null, key: "gw_abcd_FULLSECRETVALUE",
};

it("shows the new key once and asks before closing it without a copy", async () => {
  vi.stubGlobal("fetch", vi.fn().mockImplementation(async (_url: string, init?: RequestInit) =>
    init?.method === "POST" ? json(created, 201) : json([]),
  ));
  renderPage(<KeysPage />);
  await userEvent.type(await screen.findByLabelText("Name"), "diablo");
  await userEvent.click(screen.getByRole("button", { name: "Create key" }));

  expect(await screen.findByText("gw_abcd_FULLSECRETVALUE")).toBeInTheDocument();
  expect(screen.getByText(/You will not see this key again/)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Copy key" })).toHaveFocus();
  expect(screen.queryByLabelText("Name")).not.toBeInTheDocument();

  await userEvent.click(screen.getByRole("button", { name: "Close" }));
  expect(screen.getByText("gw_abcd_FULLSECRETVALUE")).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "Close anyway" }));
  expect(screen.queryByText("gw_abcd_FULLSECRETVALUE")).not.toBeInTheDocument();
  expect(screen.getByLabelText("Name")).toHaveFocus();
});

it("asks for a name next to the field", async () => {
  const fetchMock = vi.fn().mockResolvedValue(json([]));
  vi.stubGlobal("fetch", fetchMock);
  renderPage(<KeysPage />);
  await userEvent.click(await screen.findByRole("button", { name: "Create key" }));
  const name = screen.getByLabelText("Name");
  expect(name).toHaveAttribute("aria-invalid", "true");
  expect(name).toHaveAccessibleDescription(/Give the key a name/);
  expect(fetchMock.mock.calls.every(([, init]) => init?.method !== "POST")).toBe(true);
});

it.each(["0", "1.5", "2147483648", ""])("does not accept %j as a limit", async (value) => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(json([])));
  renderPage(<KeysPage />);
  const rpm = await screen.findByLabelText("Requests per minute");
  await userEvent.clear(rpm);
  if (value) await userEvent.type(rpm, value);
  expect(rpm).toHaveAttribute("aria-invalid", "true");
  expect(rpm).toHaveAccessibleDescription(/at least 1/);
  expect(screen.getByRole("button", { name: "Create key" })).toBeDisabled();
});

const existing = { ...created, key: undefined };

function stubKeys(onPatch: () => Promise<Response>) {
  const fetchMock = vi.fn().mockImplementation(async (_url: string, init?: RequestInit) =>
    init?.method === "PATCH" ? onPatch() : json([existing]),
  );
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

it("shows the error when a key update fails", async () => {
  stubKeys(async () => json({ error: { message: "key is locked", type: "x", code: "locked" } }, 409));
  renderPage(<KeysPage />);
  await userEvent.click(await screen.findByRole("button", { name: "Disable diablo" }));
  await userEvent.click(screen.getByRole("button", { name: "Disable key" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("key is locked");
});

it("sends one update when Disable key is clicked twice", async () => {
  let finish: (response: Response) => void = () => {};
  const fetchMock = stubKeys(() => new Promise((resolve) => (finish = resolve)));
  renderPage(<KeysPage />);
  await userEvent.click(await screen.findByRole("button", { name: "Disable diablo" }));
  await userEvent.click(screen.getByRole("button", { name: "Disable key" }));
  const confirm = screen.getByRole("button", { name: "Disable key" });
  await waitFor(() => expect(confirm).toBeDisabled());
  await userEvent.click(confirm);
  expect(fetchMock.mock.calls.filter(([, init]) => init?.method === "PATCH")).toHaveLength(1);
  finish(json({ ...existing, active: false }));
  await waitFor(() => expect(confirm).not.toBeInTheDocument());
  expect(screen.getByRole("button", { name: /^(Disable|Enable) diablo$/ })).toHaveFocus();
});

it("shows the limit hint on the edit row and keeps Save disabled", async () => {
  stubKeys(async () => json(existing));
  renderPage(<KeysPage />);
  await userEvent.click(await screen.findByRole("button", { name: "Edit diablo" }));
  const rpm = screen.getAllByLabelText("Requests per minute").at(-1)!;
  await userEvent.clear(rpm);
  await userEvent.type(rpm, "0");
  expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();
  expect(screen.getByText(/at least 1/)).toBeInTheDocument();
});

async function createKey(name: string) {
  const field = screen.getByLabelText("Name");
  await userEvent.type(field, name);
  await userEvent.click(screen.getByRole("button", { name: "Create key" }));
}

it("resets the form and the copied state when a second key is created", async () => {
  let count = 0;
  vi.stubGlobal("fetch", vi.fn().mockImplementation(async (_url: string, init?: RequestInit) => {
    if (init?.method !== "POST") return json([]);
    count += 1;
    return json({ ...created, id: `k${count}`, key: `gw_secret_${count}` }, 201);
  }));
  const user = userEvent.setup();
  renderPage(<KeysPage />);
  await screen.findByLabelText("Name");
  await createKey("one");
  await screen.findByText("gw_secret_1");
  await user.click(screen.getByRole("button", { name: "Copy key" }));
  await user.click(await screen.findByRole("button", { name: "Done" }));
  expect(screen.getByLabelText("Name")).toHaveValue("");

  await createKey("two");
  await screen.findByText("gw_secret_2");
  expect(screen.getByRole("button", { name: "Copy key" })).toBeInTheDocument();
  expect(screen.queryByText("gw_secret_1")).not.toBeInTheDocument();
});

it("tells the operator when the clipboard is not available", async () => {
  vi.stubGlobal("fetch", vi.fn().mockImplementation(async (_url: string, init?: RequestInit) =>
    init?.method === "POST" ? json(created, 201) : json([]),
  ));
  renderPage(<KeysPage />);
  await screen.findByLabelText("Name");
  await createKey("diablo");
  await screen.findByText("gw_abcd_FULLSECRETVALUE");
  Object.defineProperty(navigator, "clipboard", {
    configurable: true,
    value: { writeText: vi.fn().mockRejectedValue(new Error("denied")) },
  });
  await userEvent.click(screen.getByRole("button", { name: "Copy key" }));
  expect(await screen.findByText(/Could not copy/)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Copied" })).not.toBeInTheDocument();
});

it("points to the form when there are no keys", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response("[]", { status: 200, headers: { "Content-Type": "application/json" } })));
  renderPage(<KeysPage />);
  expect(await screen.findByText(/No keys yet/)).toBeInTheDocument();
  expect(screen.queryByRole("table")).not.toBeInTheDocument();
});

it("polls the keys so today's usage moves without a reload", async () => {
  vi.useFakeTimers();
  const fetchMock = vi.fn()
    .mockResolvedValueOnce(json([{ ...existing, tokens_used_today: 120 }]))
    .mockResolvedValueOnce(json([{ ...existing, tokens_used_today: 450 }]));
  vi.stubGlobal("fetch", fetchMock);
  renderPage(<KeysPage />);
  await act(() => vi.advanceTimersByTimeAsync(0));
  expect(screen.getByText("120 of 200,000")).toBeInTheDocument();

  await act(() => vi.advanceTimersByTimeAsync(POLL_MS - 1));
  expect(fetchMock).toHaveBeenCalledTimes(1);

  await act(() => vi.advanceTimersByTimeAsync(50));
  expect(fetchMock).toHaveBeenCalledTimes(2);
  expect(screen.getByText("450 of 200,000")).toBeInTheDocument();
});

it("shows a dash, not 0, when the limiter could not read today's usage", async () => {
  stubKeys(async () => json({}));
  renderPage(<KeysPage />);
  const unknown = await screen.findByTitle("Unknown, the limiter could not read usage");
  expect(unknown).toHaveTextContent("– of 200,000");
});

it("edits a key through a labelled form and saves on Enter", async () => {
  const fetchMock = stubKeys(async () => json(existing));
  renderPage(<KeysPage />);
  await userEvent.click(await screen.findByRole("button", { name: "Edit diablo" }));
  const rpm = screen.getAllByLabelText("Requests per minute").at(-1)!;
  expect(rpm).toHaveFocus();
  expect(screen.getAllByLabelText("Tokens per minute")).toHaveLength(2);
  expect(screen.getAllByLabelText("Tokens per day")).toHaveLength(2);
  expect(screen.getAllByLabelText(/Per-user requests per minute/)).toHaveLength(2);
  await userEvent.clear(rpm);
  await userEvent.type(rpm, "90{Enter}");
  await waitFor(() => expect(screen.queryByRole("button", { name: "Save" })).not.toBeInTheDocument());
  const patch = fetchMock.mock.calls.find(([, init]) => init?.method === "PATCH")!;
  expect(JSON.parse(patch[1].body)).toMatchObject({ rpm_limit: 90, tpm_limit: 20000, daily_tokens: 200000, user_rpm_limit: null });
  expect(screen.getByRole("button", { name: "Edit diablo" })).toHaveFocus();
});

it("cancels editing with Escape and returns focus to Edit", async () => {
  const fetchMock = stubKeys(async () => json(existing));
  renderPage(<KeysPage />);
  await userEvent.click(await screen.findByRole("button", { name: "Edit diablo" }));
  await userEvent.keyboard("{Escape}");
  expect(screen.queryByRole("button", { name: "Save" })).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Edit diablo" })).toHaveFocus();
  expect(fetchMock.mock.calls.some(([, init]) => init?.method === "PATCH")).toBe(false);
});

it("marks an invalid edit field and ties it to the hint", async () => {
  stubKeys(async () => json(existing));
  renderPage(<KeysPage />);
  await userEvent.click(await screen.findByRole("button", { name: "Edit diablo" }));
  const daily = screen.getAllByLabelText("Tokens per day").at(-1)!;
  await userEvent.clear(daily);
  expect(daily).toHaveAttribute("aria-invalid", "true");
  const hint = screen.getByText(/at least 1/);
  expect(daily).toHaveAttribute("aria-describedby", hint.id);
});

const budgetKey = (used: number | null, daily = 100) => ({ ...created, key: undefined, daily_tokens: daily, tokens_used_today: used });

async function renderBudget(used: number | null) {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(json([budgetKey(used)])));
  renderPage(<KeysPage />);
  return screen.findByRole("meter", { name: "Tokens used today" });
}

it.each([
  [50, "accent", false],
  [85, "warn", false],
  [100, "bad", true],
  [140, "bad", true],
])("budget at %i of 100 uses the %s tone", async (used, tone, badText) => {
  const meter = await renderBudget(used);
  expect(meter).toHaveAttribute("data-tone", tone);
  expect(meter).toHaveAttribute("aria-valuenow", String(used));
  expect(meter).toHaveAttribute("aria-valuemax", "100");
  expect(screen.getByText(`${used} of 100`).classList.contains("text-bad")).toBe(badText);
});

it("shows the empty track with no fill when usage is unknown", async () => {
  const meter = await renderBudget(null);
  expect(meter).not.toHaveAttribute("aria-valuenow");
  expect(meter.querySelector("[data-fill]")).toBeNull();
});

it("reserves the table height with a skeleton while loading", async () => {
  let finish: (response: Response) => void = () => {};
  vi.stubGlobal("fetch", vi.fn().mockImplementation(() => new Promise((resolve) => (finish = resolve))));
  const { container } = renderPage(<KeysPage />);
  expect(screen.getByRole("status")).toHaveTextContent("Loading");
  expect(container.querySelectorAll("[data-skeleton-row]")).toHaveLength(5);
  finish(json([existing]));
  expect(await screen.findByRole("table")).toBeInTheDocument();
  expect(screen.queryByRole("status")).not.toBeInTheDocument();
});

it("asks before disabling a key and does nothing on cancel", async () => {
  const fetchMock = stubKeys(async () => json({ ...existing, active: false }));
  renderPage(<KeysPage />);
  await userEvent.click(await screen.findByRole("button", { name: "Disable diablo" }));
  expect(screen.getByText(/Its requests get 401 at once/)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Disable key" })).toHaveFocus();
  await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
  expect(screen.getByRole("button", { name: "Disable diablo" })).toHaveFocus();
  expect(fetchMock.mock.calls.some(([, init]) => init?.method === "PATCH")).toBe(false);

  await userEvent.click(screen.getByRole("button", { name: "Disable diablo" }));
  await userEvent.click(screen.getByRole("button", { name: "Disable key" }));
  const patch = await waitFor(() => fetchMock.mock.calls.find(([, init]) => init?.method === "PATCH")!);
  expect(JSON.parse(patch[1].body)).toEqual({ active: false });
});

const many = [
  { ...existing, id: "a", name: "loadtest-1", key_prefix: "gw_aaaa", created_at: "2026-12-10T10:00:00Z" },
  { ...existing, id: "b", name: "diablo-local", key_prefix: "gw_bbbb", created_at: "2026-12-14T10:00:00Z" },
  { ...existing, id: "c", name: "loadtest-2", key_prefix: "gw_cccc", created_at: "2026-12-12T10:00:00Z" },
];

const names = () => screen.getAllByRole("row").slice(1).map((row) => row.querySelector("td")?.textContent ?? "");

it("lists keys newest first and filters them by name or prefix in the URL", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(json(many)));
  renderPage(
    <Routes>
      <Route path="/admin/keys" element={<><KeysPage /><Location /></>} />
    </Routes>,
    "/admin/keys?q=load",
  );
  await screen.findByRole("table");
  expect(names()).toEqual(["loadtest-2gw_cccc", "loadtest-1gw_aaaa"]);
  expect(screen.getByText("2 of 3 keys")).toBeInTheDocument();
  const search = screen.getByLabelText("Search keys");
  await userEvent.clear(search);
  await userEvent.type(search, "gw_bb");
  expect(names()).toEqual(["diablo-localgw_bbbb"]);
  expect(screen.getByTestId("location")).toHaveTextContent("/admin/keys?q=gw_bb");
  await userEvent.clear(search);
  expect(names()).toEqual(["diablo-localgw_bbbb", "loadtest-2gw_cccc", "loadtest-1gw_aaaa"]);
  expect(screen.getByText("3 keys, newest first")).toBeInTheDocument();
});

it("clears the search and marks the new key's row", async () => {
  const fresh = { ...created, id: "n", name: "fresh", key_prefix: "gw_nnnn", created_at: "2026-12-15T10:00:00Z" };
  let list = many;
  vi.stubGlobal("fetch", vi.fn().mockImplementation(async (_url: string, init?: RequestInit) => {
    if (init?.method === "POST") {
      list = [...many, { ...fresh, key: undefined }];
      return json(fresh, 201);
    }
    return json(list);
  }));
  renderPage(<KeysPage />, "/?q=load");
  await screen.findByRole("table");
  await createKey("fresh");
  await screen.findByText("gw_abcd_FULLSECRETVALUE");
  await waitFor(() => expect(names()[0]).toBe("freshgw_nnnn"));
  expect(screen.getAllByRole("row")[1]).toHaveAttribute("data-new");
});
