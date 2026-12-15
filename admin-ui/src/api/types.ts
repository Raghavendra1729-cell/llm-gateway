export type ApiKey = {
  id: string;
  name: string;
  key_prefix: string;
  rpm_limit: number;
  tpm_limit: number;
  daily_tokens: number;
  user_rpm_limit: number | null;
  active: boolean;
  created_at: string;
  tokens_used_today: number | null;
};

export type CreatedKey = ApiKey & { key: string };

export type NewKey = {
  name: string;
  rpm_limit: number;
  tpm_limit: number;
  daily_tokens: number;
  user_rpm_limit?: number;
};

export type KeyPatch = Partial<{
  rpm_limit: number;
  tpm_limit: number;
  daily_tokens: number;
  user_rpm_limit: number | null;
  active: boolean;
}>;

export type RefusedMinute = { minute: string; status: string; count: number };

export type Refusal = { minute: string; key_id: string; status: string; count: number };

export type MinuteCount = { minute: string; provider: string | null; requests: number };

export type Summary = {
  day: string;
  requests: number;
  prompt_tokens: number;
  completion_tokens: number;
  failovers: number;
  per_minute: MinuteCount[];
  refused?: Partial<Record<string, number>>;
  refused_per_minute?: RefusedMinute[];
};

export type UsageRecord = {
  id: number;
  request_id: string;
  client_request_id: string | null;
  key_id: string;
  alias: string;
  provider: string | null;
  model: string | null;
  prompt_tokens: number;
  completion_tokens: number;
  tokens_estimated: boolean;
  status: string;
  failovers: number;
  ttft_ms: number | null;
  total_ms: number;
  gateway_ms: number;
  created_at: string;
};

export type RequestPage = { data: UsageRecord[]; next_cursor: number | null };

export type RequestQuery = {
  key_id?: string;
  provider?: string;
  status?: string;
  failovers_gt0?: boolean;
  client_request_id?: string;
};

export type ProviderState = "up" | "down" | "disabled" | "unconfigured" | "unknown";

export type ProviderEvent = { event: string; created_at: string };

export type Provider = {
  name: string;
  state: ProviderState;
  breaker: "closed" | "open" | "half_open";
  consecutive_failures: number;
  since: string | null;
  last_latency_ms: number | null;
  last_seen: string | null;
  enabled: boolean;
  health_check: boolean;
  events: ProviderEvent[];
  events_unavailable?: boolean;
};
