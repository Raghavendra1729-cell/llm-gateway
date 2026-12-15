import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import { RequestsPage } from "../pages/RequestsPage";
import { json, renderPage } from "./helpers";

afterEach(() => vi.unstubAllGlobals());

const stub = (refusals: (url: string) => Response, urls: string[] = []) =>
  vi.stubGlobal("fetch", vi.fn().mockImplementation(async (url: string) => {
    urls.push(url);
    if (url.startsWith("/admin/refusals")) return refusals(url);
    if (url.startsWith("/admin/requests")) return json({ data: [], next_cursor: null });
    if (url.startsWith("/admin/keys")) return json([{ id: "k1", name: "diablo", key_prefix: "gw_ab" }]);
    return json([]);
  }));

it("says so when nothing was refused", async () => {
  stub(() => json({ data: [] }));
  renderPage(<RequestsPage />);
  expect(await screen.findByText("No refused requests yet.")).toBeInTheDocument();
});

it("shows reason, count and key name for each row", async () => {
  stub(() => json({ data: [
    { minute: "2026-12-14T10:01:00Z", key_id: "k1", status: "rate_limited", count: 12 },
    { minute: "2026-12-14T10:00:00Z", key_id: "k9-unknown-key-id", status: "budget_exceeded", count: 3 },
  ] }));
  renderPage(<RequestsPage />);
  const section = (await screen.findByRole("region", { name: "Refused requests" }));
  const rows = await within(section).findAllByRole("row");
  expect(rows).toHaveLength(3);
  expect(within(rows[1]!).getByText("Rate limited")).toBeInTheDocument();
  expect(within(rows[1]!).getByText("12")).toBeInTheDocument();
  expect(within(rows[1]!).getByText("diablo")).toBeInTheDocument();
  expect(within(rows[2]!).getByText("Over daily budget")).toBeInTheDocument();
  expect(within(rows[2]!).getByText("k9-unknown-k…")).toBeInTheDocument();
});

it("shows an error when the refusals call fails", async () => {
  stub(() => json({ error: { message: "refusals down", type: "x", code: "boom" } }, 500));
  renderPage(<RequestsPage />);
  expect(await screen.findByText(/refusals down/)).toBeInTheDocument();
});

it("sends the chosen reason as status", async () => {
  const urls: string[] = [];
  stub(() => json({ data: [] }), urls);
  renderPage(<RequestsPage />);
  await screen.findByText("No refused requests yet.");
  await userEvent.selectOptions(screen.getByLabelText("Reason"), "user_rate_limited");
  await vi.waitFor(() => expect(urls.some((u) => u.startsWith("/admin/refusals") && u.includes("status=user_rate_limited"))).toBe(true));
});
