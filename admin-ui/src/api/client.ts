export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
    readonly retryAfter: number | null = null,
  ) {
    super(message);
  }
}

export class NetworkError extends Error {
  constructor() {
    super("Cannot reach the gateway API");
  }
}

type Options = {
  adminKey: string;
  method?: string;
  body?: unknown;
  signal?: AbortSignal;
  query?: Record<string, string | number | boolean | undefined>;
};

function withQuery(path: string, query: Options["query"]): string {
  const params = new URLSearchParams();
  for (const [name, value] of Object.entries(query ?? {})) {
    if (value !== undefined && value !== "" && value !== false) params.set(name, String(value));
  }
  const text = params.toString();
  return text ? `${path}?${text}` : path;
}

export async function errorFrom(response: Response): Promise<ApiError> {
  const body: unknown = await response.json().catch(() => null);
  const detail = (body as { error?: { code?: unknown; message?: unknown } } | null)?.error;
  const code = typeof detail?.code === "string" ? detail.code : "unknown";
  const message =
    typeof detail?.message === "string" ? detail.message : response.statusText || `Request failed (${response.status})`;
  const wait = Number(response.headers.get("Retry-After"));
  return new ApiError(response.status, code, message, Number.isFinite(wait) && wait > 0 ? wait : null);
}

export async function request<T>(path: string, options: Options): Promise<T> {
  const headers: Record<string, string> = { "X-Admin-Key": options.adminKey };
  if (options.body !== undefined) headers["Content-Type"] = "application/json";
  let response: Response;
  try {
    response = await fetch(withQuery(path, options.query), {
      method: options.method ?? "GET",
      headers,
      body: options.body === undefined ? undefined : JSON.stringify(options.body),
      signal: options.signal,
    });
  } catch (error) {
    if (options.signal?.aborted) throw error;
    throw new NetworkError();
  }
  if (!response.ok) throw await errorFrom(response);
  return (await response.json()) as T;
}
