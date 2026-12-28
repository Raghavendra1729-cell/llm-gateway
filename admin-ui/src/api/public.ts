import { NetworkError, errorFrom } from "./client";

export type RunRequest = {
  n: number;
  created_at: string;
  app: string;
  alias: string;
  provider: string | null;
  model: string | null;
  status: string;
  prompt_tokens: number;
  completion_tokens: number;
  tokens_estimated: boolean;
  failovers: number;
  total_ms: number;
  gateway_ms: number;
};

export type Run = {
  live: boolean;
  started_at: string;
  finished_at: string | null;
  total: number;
  // Seconds after the start. These requests reached no provider, so they are not in `requests`.
  refused_at: number[];
  requests: RunRequest[];
};

export type Breaker = "closed" | "open" | "half_open";

export type PublicProvider = { name: string; breaker: Breaker };

export type PublicEvent = { provider: string; event: string; created_at: string };

export type KeyLimits = { rpm: number; tpm: number; daily_tokens: number; user_rpm: number | null };

export type TryLimits = { per_address_rpm: number; all_visitors_rpm: number };

export type PublicPage = {
  generated_at: string;
  run: Run | null;
  providers: PublicProvider[];
  events: PublicEvent[];
  // Null when the gateway has no example key.
  limits: KeyLimits | null;
  try_limits: TryLimits;
};

export type TryCase = "answer" | "failover" | "unknown_model" | "wrong_key";

export type TryResult = {
  request: { model: string };
  status: number;
  took_ms: number;
  // Null when no provider was asked.
  gateway_ms: number | null;
  provider_ms: number | null;
  headers: Record<string, string>;
  body: unknown;
};

// No admin header is ever sent from here.
async function call<T>(path: string, init: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(path, init);
  } catch (error) {
    if (init.signal?.aborted) throw error;
    throw new NetworkError();
  }
  if (!response.ok) throw await errorFrom(response);
  return (await response.json()) as T;
}

export const getPublicPage = (signal: AbortSignal) => call<PublicPage>("/public/page", { signal });

export const startExampleRun = () => call<Omit<Run, "requests">>("/public/demo", { method: "POST" });

export const tryOne = (name: TryCase) =>
  call<TryResult>("/public/try", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ case: name }),
  });
