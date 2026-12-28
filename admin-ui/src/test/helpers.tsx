import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import type { ReactElement } from "react";
import { MemoryRouter } from "react-router-dom";
import type { Run, RunRequest } from "../api/public";
import { AdminKeyProvider } from "../auth/AdminKeyContext";

export function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

export const refused = () =>
  json({ error: { message: "bad key", type: "auth", code: "invalid_admin_key" } }, 401);

export function renderPage(page: ReactElement, path?: string) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <AdminKeyProvider initialKey="test-key">
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={path ? [path] : undefined}>{page}</MemoryRouter>
      </QueryClientProvider>
    </AdminKeyProvider>,
  );
}

export const exampleRequest = (fields: Partial<RunRequest> = {}): RunRequest => ({
  n: 0, created_at: "2026-12-29T10:00:05Z", app: "search", alias: "demo-fast", provider: "sim-a", model: "sim-small", status: "ok",
  prompt_tokens: 12, completion_tokens: 34, tokens_estimated: false, failovers: 0, total_ms: 900, gateway_ms: 3, ...fields,
});

export const exampleRun = (fields: Partial<Run> = {}): Run => ({
  live: false, started_at: "2026-12-29T10:00:00Z", finished_at: "2026-12-29T10:00:26Z", total: 45, refused_at: [], requests: [exampleRequest()], ...fields,
});
