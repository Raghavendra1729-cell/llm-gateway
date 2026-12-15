import { request } from "./client";
import type {
  ApiKey,
  CreatedKey,
  KeyPatch,
  NewKey,
  Provider,
  RequestQuery,
  RequestPage,
  Refusal,
  UsageRecord,
  Summary,
} from "./types";

export const checkSession = (adminKey: string) => request<{ ok: boolean }>("/admin/session", { adminKey });

export const listKeys = (adminKey: string, signal?: AbortSignal) =>
  request<ApiKey[]>("/admin/keys", { adminKey, signal });

export const createKey = (adminKey: string, body: NewKey) =>
  request<CreatedKey>("/admin/keys", { adminKey, method: "POST", body });

export const patchKey = (adminKey: string, id: string, body: KeyPatch) =>
  request<ApiKey>(`/admin/keys/${id}`, { adminKey, method: "PATCH", body });

export const listProviders = (adminKey: string, signal?: AbortSignal) =>
  request<Provider[]>("/admin/providers", { adminKey, signal });

export const setProviderEnabled = (adminKey: string, name: string, enabled: boolean) =>
  request<Provider>(`/admin/providers/${encodeURIComponent(name)}/${enabled ? "enable" : "disable"}`, {
    adminKey,
    method: "POST",
  });

export const listRequests = (
  adminKey: string,
  filters: RequestQuery,
  cursor: number | undefined,
  signal?: AbortSignal,
  limit = 50,
) => request<RequestPage>("/admin/requests", { adminKey, signal, query: { ...filters, cursor, limit } });

export const getSummary = (adminKey: string, signal?: AbortSignal) =>
  request<Summary>("/admin/usage/summary", { adminKey, signal });

export const getRequest = (adminKey: string, requestId: string, signal?: AbortSignal) =>
  request<UsageRecord>(`/admin/requests/${encodeURIComponent(requestId)}`, { adminKey, signal });

export async function listRefusals(adminKey: string, status: string | undefined, signal?: AbortSignal) {
  const body = await request<{ data?: Refusal[] }>("/admin/refusals", { adminKey, signal, query: { status, limit: 100 } });
  return body.data ?? [];
}
