import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import type { ReactElement } from "react";
import { MemoryRouter } from "react-router-dom";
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
