import { NetworkError, errorFrom } from "./client";

export type ModelTokens = { model: string; prompt_tokens: number; completion_tokens: number };

export type KeyLimits = { rpm: number; tpm: number; daily_tokens: number; user_rpm: number | null };

export type PublicSummary = {
  generated_at: string;
  window_hours: number;
  all_time: { requests: number; tokens: number; first_request_at: string | null };
  window: {
    requests: number;
    ok: number;
    errors: number;
    success_rate: number | null;
    prompt_tokens: number;
    completion_tokens: number;
    failovers: number;
    requests_with_failover: number;
    p50_ms: number | null;
    p95_ms: number | null;
    ttft_p50_ms: number | null;
    ttft_p95_ms: number | null;
    gateway_p50_ms: number | null;
    gateway_p95_ms: number | null;
    by_status: Record<string, number>;
    by_provider: Record<string, number>;
    tokens_by_model: ModelTokens[];
  };
  refused: Partial<Record<string, number>>;
  refused_total: number;
  // Missing on a gateway older than this page.
  limits?: KeyLimits | null;
  try_limits?: { per_address_rpm: number; all_visitors_rpm: number };
};

export type TimePoint = {
  t: string;
  requests: number;
  errors: number;
  p50_ms: number | null;
  p95_ms: number | null;
};

export type PublicTimeseries = { bucket_s: number; points: TimePoint[] };

export type PublicProvider = {
  name: string;
  state: "up" | "down" | "disabled" | "unconfigured" | "unknown";
  breaker: "closed" | "open" | "half_open";
  last_latency_ms: number | null;
  last_seen: string | null;
  since: string | null;
  health_check: boolean;
  requests_24h: number;
  errors_24h: number;
  p50_ms_24h: number | null;
};

export type PublicEvent = { provider: string; event: string; created_at: string };

export type PublicProviders = { providers: PublicProvider[]; events: PublicEvent[] };

export type PublicRequest = {
  id: number;
  created_at: string;
  key: string;
  app: string | null;
  alias: string;
  provider: string | null;
  model: string | null;
  status: string;
  prompt_tokens: number;
  completion_tokens: number;
  tokens_estimated: boolean;
  failovers: number;
  ttft_ms: number | null;
  total_ms: number;
  gateway_ms: number;
};

export type PublicRequestPage = { data: PublicRequest[]; next_cursor: number | null };

// No admin header is ever sent from here.
async function get<T>(path: string, query: Record<string, string | number | undefined>, signal?: AbortSignal): Promise<T> {
  const params = new URLSearchParams();
  for (const [name, value] of Object.entries(query)) if (value !== undefined) params.set(name, String(value));
  const text = params.toString();
  let response: Response;
  try {
    response = await fetch(text ? `${path}?${text}` : path, { signal });
  } catch (error) {
    if (signal?.aborted) throw error;
    throw new NetworkError();
  }
  if (!response.ok) throw await errorFrom(response);
  return (await response.json()) as T;
}

export const getPublicSummary = (signal?: AbortSignal) => get<PublicSummary>("/public/summary", {}, signal);

export const getPublicTimeseries = (signal?: AbortSignal) => get<PublicTimeseries>("/public/timeseries", {}, signal);

export const getPublicProviders = (signal?: AbortSignal) => get<PublicProviders>("/public/providers", {}, signal);

export const getPublicRequests = (cursor?: number, signal?: AbortSignal) =>
  get<PublicRequestPage>("/public/requests", { limit: 25, cursor }, signal);

export type DemoStart = { run_id: string; total: number; expires_in_s: number };

export type DemoProgress = {
  run_id: string;
  total: number;
  sent: number;
  ok: number;
  failed: number;
  refused: number;
  failovers: number;
  finished: boolean;
};

async function post<T>(path: string, body: unknown): Promise<T> {
  let response: Response;
  try {
    response = await fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
  } catch {
    throw new NetworkError();
  }
  if (!response.ok) throw await errorFrom(response);
  return (await response.json()) as T;
}

export const startPublicDemo = (previousRunId?: string) =>
  post<DemoStart>("/public/demo", previousRunId ? { previous_run_id: previousRunId } : {});

export type TryCase = "answer" | "failover" | "unknown_model" | "wrong_key";

export type TryResult = {
  request: { model: string };
  status: number;
  took_ms: number;
  // Null when no provider was asked, missing on an older gateway.
  gateway_ms?: number | null;
  provider_ms?: number | null;
  headers: Record<string, string>;
  body: unknown;
};

export const tryOne = (name: TryCase) => post<TryResult>("/public/try", { case: name });

export const getDemoProgress = (runId: string, signal?: AbortSignal) =>
  get<DemoProgress>(`/public/demo/${encodeURIComponent(runId)}`, {}, signal);
