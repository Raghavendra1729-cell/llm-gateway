# Architecture

How the gateway works inside, and where it runs. How a commit gets onto the VM is in [DEPLOYMENT.md](DEPLOYMENT.md), monitoring is in [OBSERVABILITY.md](OBSERVABILITY.md), and running it day to day (backups, logs, failures) is in [OPERATIONS.md](OPERATIONS.md).

## High level

### Parts

- HTTP layer: FastAPI, async, one shared httpx client for upstream calls. I used Python 3.13 and FastAPI so all three projects share one stack.
- Auth: gateway key to key record.
- Limits: one atomic Redis script for requests per minute, tokens per minute, tokens per day and an optional per-user requests per minute. I used one script and not separate checks because a request failing a later check would already be charged for the earlier ones (D1). This gateway is the one place rate limiting lives (D25).
- Router: alias to an ordered list of providers, so I can change providers without touching Diablo (D18). It skips providers that are down, disabled, unconfigured (empty `api_key_env`, such as HF locally), have an open breaker or lack a capability the request uses.
- Usage queue with a background writer to Postgres, and a counter for refused requests with its own writer. I did not write the row inside the request because that fails when Postgres is down (D14).
- Provider client, stream relay and a background health checker.
- Admin API and a small React dashboard served at `/dashboard`: a public page with example traffic only, and the admin pages under `/dashboard/admin`. The Dockerfile has three targets: `dashboard` (builds the UI), `mock` and `gateway` (the default, API plus built UI).
- Two mock providers (OpenAI format) for tests, demos and the load test. They are real servers with runtime controls; I did not patch HTTP in the tests (D22).

### One request

```mermaid
flowchart TD
    C[Client] --> A[Auth: key lookup]
    A -->|bad key| E1[401]
    A --> R[Router: targets with the needed capabilities, usable ones in order]
    R -->|unknown model, or none usable| E4[400 or 503, no slot and no quota used]
    R --> Q[Reserve a usage slot]
    Q -->|queue full| E3[503]
    Q --> L[Admit script: limits and budget]
    L -->|over limit| E2[429 or 503, counted as refused]
    L --> P[Provider attempt]
    P -->|fails before first chunk: next target| P
    P --> S[Relay to client]
    S --> CL[Call.close: row queued, limits settled]
    CL --> U[Usage queue]
    U --> W[Writer]
    W --> PG[(Postgres)]
```

The router runs before the slot and the limits, so a request for an unknown model or with no usable provider takes no slot, uses no quota and is not counted as refused. A failure before the first chunk moves on to the next target the router picked, at most `MAX_TRIES` in all; a target that stopped being usable in the meantime is skipped.

### Stores

| Store | Holds | Why |
|---|---|---|
| Postgres | keys, usage records, refused counts, provider events | Must survive restarts; unique request id |
| Redis | rate limit buckets, daily budget counters, key cache | Fast and atomic; losing it is acceptable |
| Process memory | provider health, breaker state, disable flags, usage queue, refusal counters, Redis-down fallback buckets | Per copy of the gateway |
| YAML config | providers, aliases, capabilities | Changes rarely, reviewed in git |

### Failures

| What breaks | What happens |
|---|---|
| Provider down (health check) | Marked down after two failed pings; router skips it |
| Provider fails before first chunk | Next target. Connection errors, timeouts and 5xx count toward the breaker |
| Provider returns 429 | Next target, breaker untouched. If nothing else is left, 429 with its Retry-After goes to the client |
| Provider returns 401, 402 or 403 | Next target. The provider is marked down and an error is logged (my misconfiguration). It stays down, health pings do not bring it back; only enabling it in the admin API (or a restart) does. This also works for a provider with no health URL |
| Provider returns 404 | Next target, error logged (wrong model or URL), breaker untouched |
| Provider returns another 4xx | Next target, breaker untouched. If nothing else answers, the caller gets the last failure's error; for a 4xx that is `upstream_rejected` with the provider's status |
| Provider never answers | Fails at `timeout_s` (non-streaming) or `first_token_timeout_s` (streaming), then the next target |
| Provider fails after first chunk | Error event, then `[DONE]`, status `stream_error`, partial usage recorded. No retry |
| All targets fail | The last failure decides: 502, 504 for a timeout, 429 for rate limiting, the provider's 4xx for a rejection |
| No usable provider | 503 `no_provider_available`, no quota spent |
| Client disconnects | Upstream call cancelled, status `client_cancelled`. The reservation is kept once a provider had the request, refunded if none did |
| Redis refuses connections | Local buckets: requests capped at `FALLBACK_RPM`, the key's tpm, no budget check. Redis is skipped for `REDIS_RETRY_S` |
| Redis times out | 503 `limiter_unavailable` with `Retry-After`, Redis skipped for `REDIS_RETRY_S` |
| Postgres down | Auth uses cached keys while they last, else 503 `auth_unavailable`. Usage rows wait in the queue. Queue full gives 503 `usage_backlog_full` |
| Gateway stops | Open streams are cancelled after 10 s, their rows written, usage queue and refusal counters flushed. A crash loses what is still in memory |

Requests refused at admission (rate limit, user limit, budget, limiter unavailable, usage queue full) are counted per minute, key and reason in `refused_requests`. They write no usage row.

## Low level

### Module layout

```
app/
  config.py          settings and providers YAML loader
  main.py            FastAPI app factory, lifespan, route and dashboard mounting
  errors.py          OpenAI-shaped error responses and handlers
  logging.py         JSON log formatter with request id
  middleware.py      request id, body size cap, JSON 500, per-request cleanup
  api/
    chat.py          /v1/chat/completions, /v1/models, disconnect watcher
    admin.py         /admin/* keys, usage, refusals, providers, session
    public.py        /public/* read-only demo stats and demo runner endpoints
    system.py        /health, /ready, /v1/status, /metrics
    deps.py          gateway key auth, admin key auth with login limit, client address
  services/
    auth.py          key hashing, HMAC Redis cache, lookup and revoke tombstones
    limiter.py       Redis rate/budget admission and settle, fallback buckets, login attempts
    bucket.lua       shared Redis token-bucket helpers
    admit.lua        atomic check and deduction of request, token, user and budget limits
    settle.lua       post-call token and budget adjustment (or refund)
    attempts.lua     per-address admin login attempt bucket
    chat.py          Call lifecycle and request orchestration
    proxy.py         provider failure classification, failover loop, response forwarding
    router.py        alias to usable provider targets with capability filtering
    status.py        per-process ProviderStatus (health, disable flags, breakers)
    health.py        background provider health checker
    breaker.py       per-provider count-based circuit breaker
    usage.py         bounded usage queue, slot reservation, background batch writer
    refusals.py      in-process refusal counters and periodic upsert flusher
    metrics.py       Prometheus registry and metric definitions
    sse.py           SSE chunk relay and usage extraction
    tokens.py        character-based token estimation
    demo.py          example traffic runner and Redis demo rate limits
    sim.py           loopback-only simulated provider mounted at /sim
    ttl_cache.py     in-memory TTL cache with per-key lock for public stats
  clients/
    provider.py      shared httpx client for upstream providers
    redis.py         Redis client setup and connection-refused vs timeout guard
    db.py            asyncpg pool setup and DB error types
  repositories/
    keys.py          api_keys queries
    usage.py         usage_records inserts, summaries and paged queries
    refusals.py      refused_requests upserts and queries
    provider_events.py  provider_events inserts and queries
    public_stats.py  demo-key-only read queries and demo row expiry/deletion
  schemas/
    chat.py          chat completion request validation
    admin.py         admin key create and update models
    public.py        bodies of POST /public/demo and /public/try
  db/
    migrate.py       applies numbered .sql files from db/migrations/
mock_provider/       fake OpenAI-compatible provider for tests, demos and load tests
admin-ui/            React + TypeScript public and admin dashboard
scripts/             seed_key.py, deploy.sh, backup.sh, restore-test.sh, vm-setup.sh
ops/                 vm-deploy (ssh forced-command dispatcher), crontab.example
monitoring/          prometheus.yml, blackbox.yml, rules/, targets/, targets.prod/, alertmanager/, grafana/
caddy-sites/         extra Caddy site files written by other apps on the VM
loadtest/            k6 scripts and saved results
```

Routes parse the request, call a service and shape the response. Services hold the logic. Clients and repositories do the I/O. The chat route is not that thin: it also runs the disconnect watcher, because Starlette does not cancel a handler when the client leaves. It runs the work and a watcher as two tasks, cancels the work if the client goes, and returns 499.

### Tables

- `api_keys`: id, name, key_hash (unique), key_prefix, rpm_limit, tpm_limit, daily_tokens, user_rpm_limit (nullable), active, created_at.
- `usage_records`: id, request_id (unique, made by the gateway), client_request_id, key_id, alias, provider, model, prompt_tokens, completion_tokens, tokens_estimated, status, failovers, ttft_ms, total_ms, gateway_ms, created_at. Indexes on (key_id, created_at), client_request_id and created_at.
- `refused_requests`: minute, key_id, status, count. Primary key (minute, key_id, status). Why counters and not rows: a key holder could otherwise write one row per refusal as fast as they can send requests. Counters cost at most one row per key, reason and minute.
- `provider_events`: id, provider, event, detail, created_at.
- `schema_migrations`: names of applied migrations.

Counters are held in process and written with one upsert every `REFUSALS_FLUSH_S` (5 s). If the write fails they stay in memory and are retried. They are flushed on shutdown and lost on a crash.

### Redis keys

| Key | Value |
|---|---|
| `key:{hmac}` | JSON of the key record, TTL `KEY_CACHE_TTL_S`; or `revoked`, a tombstone written when a key is turned off |
| `rl:req:{key_id}` | request bucket |
| `rl:tok:{key_id}` | token bucket |
| `rl:user:{key_id}:{h}` | per-user request bucket |
| `rl:admin:{address}` | failed admin login attempt bucket (10 attempts, refills 1 per minute) |
| `budget:{key_id}:{yyyymmdd}` | tokens used today, expires after 48 hours |
| `demo:ip:{address}` | per-address cooldown for `POST /public/demo` (1 run per minute, expires after 60 s) |
| `demo:day:{yyyymmdd}` | UTC daily run counter for `POST /public/demo` (50 runs a day, expires after 24 hours) |
| `demo:tries:{minute}` | single requests from all visitors in this minute for `POST /public/try` (60, expires after 60 s) |
| `demo:try:{address}` | per-address bucket for `POST /public/try` (10 a minute) |

The `key:` name is HMAC-SHA256 of the sha256 of the key, with the secret `KEY_CACHE_SECRET` (random per process when empty, so set it when several processes share Redis). Someone who writes a record into Redis cannot place it under a token they choose. Limit: with Redis write access they can still overwrite entries or delete budgets, so Redis is published on 127.0.0.1 only. Breaker and health state are not in Redis.

### Keys

A key is `gw_` plus a random string. Only its sha256 is stored, plus a 10 character prefix for display. The full key is shown once. PATCH removes the cached record, or writes a `revoked` tombstone when the key is now inactive, so changes apply at once; when Redis cannot be reached the PATCH answers 503 `cache_unavailable` instead of 200, because the old cached record would live on. Lookups fill the cache with `SET NX`, so they never overwrite a tombstone. A token that does not have the issued shape is a 401 before Redis or Postgres is asked, and a well-shaped key Postgres does not know is remembered as `unknown` for 10 seconds.

### Admission and settle

The admit script checks requests, tokens, the daily budget and the user bucket together.

- User bucket: only if the request has a `user` and the key has `user_rpm_limit`. Capacity user_rpm_limit, refill user_rpm_limit/60 per second, costs 1 per request (not tokens).
- Request bucket: capacity rpm, refill rpm/60 per second, costs 1.
- Token bucket: capacity tpm, refill tpm/60 per second, costs the estimate.
- Budget: a counter, passes if used + estimate is at most the daily limit. The budget day (in the key name) comes from the app clock in UTC; the buckets use Redis `TIME`, so several copies agree on refill.
- If all pass, it deducts all. If any fails, it deducts nothing and says which one and the retry-after. If the budget key does not exist it returns "seed needed", and the service sets it with `SET NX EX 172800` from today's sum in Postgres, then calls again.

The estimate is the characters of the whole body divided by 4, plus the completion cap times `n`. The cap is `max_tokens` (or `max_completion_tokens`), else `DEFAULT_MAX_TOKENS`, which is also sent upstream when the client sent none. An estimate bigger than the key's tpm or daily budget gets a 400.

Settle runs once per call, from `Call.finish` (awaited for a non-streaming answer so its header shows the settled value, otherwise from `Call.close`): `diff = actual - estimate`; the token bucket moves by -diff and the budget counter by +diff, never below 0. If no provider was reached, `settle.lua` gives back the tokens and also the request and per-user allowance. Not refunded: requests admitted by the in-process fallback while Redis was down, and a `limiter_unavailable` (the gateway cannot know whether Redis charged it).

### Router, health, breaker

`targets_for(config, alias, status, used)` takes the alias entries in order, drops providers whose `supports` list lacks a capability the request uses, then keeps the usable ones (enabled, not down, breaker allows). A request uses `tools` when `tools` or `functions` is non-empty, and `response_format` when it is anything but `{"type": "text"}`. If no provider in the alias supports it: 400 `invalid_request`. If none is usable: 503.

Health and breaker state live in one `ProviderStatus` per process. A request checks it again before each attempt, so a skipped provider does not use up a try.

Health: a background task pings each health URL every `HEALTH_INTERVAL_S`. Two failures in a row mark it down. One success marks it up. A provider with no health URL (Hugging Face) starts as unknown, which routing treats as up, and is shown up after its first real answer (a streaming answer counts as a success only when it reaches `[DONE]`); only the breaker and a credential error take it out. A provider marked down for credentials ignores pings until enabled again. State changes write a `provider_events` row.

Breaker, per provider:

```mermaid
stateDiagram-v2
    [*] --> CLOSED
    CLOSED --> OPEN: BREAKER_FAILURES failures within BREAKER_WINDOW_S
    OPEN --> HALF_OPEN: BREAKER_COOLDOWN_S passed, one trial allowed
    HALF_OPEN --> CLOSED: trial succeeds (a stream only when it reaches DONE)
    HALF_OPEN --> OPEN: trial fails
```

Each attempt gets a generation number. When the breaker changes state the generation moves on and an outcome with an old generation is ignored, so a slow request cannot close a breaker that opened after it started. The breaker takes a clock function so tests do not sleep.

### Failover and relay

`kind_of(status)` names each provider failure once: busy (429), credentials (401, 402, 403), not_found (404), rejected (other 4xx), fault (5xx, transport errors, timeouts, broken answers). `BREAKER_ACTION` and `failure_error` both read from it. Only faults count against the breaker. A 200 whose body or first event carries an `error` is classed by its type: provider-side is a fault, request-side is rejected.

Failover is allowed only before the first chunk goes to the client. For a stream the proxy pulls the first chunk before it starts the response, so the headers name the provider that really answered. `first_token_timeout_s` covers connect, headers and the first event; `timeout_s` is the read timeout for a non-streaming call and the idle time between chunks.

The relay forwards upstream SSE lines as they arrive without re-serialising them; it parses a copy to read usage. It reads upstream only after the client took the previous chunk, so nothing is buffered without bound. The gateway sets `stream_options.include_usage`; without provider usage, tokens are estimated from the characters of content, reasoning and tool calls, and `tokens_estimated` is true. `ok` is set only after `[DONE]`; an unexpected end is `stream_error`. `STREAM_MAX_SECONDS` is a hard limit. `ttft_ms` is the time to the first chunk with content, tool calls or reasoning, not the role chunk.

### Who ends a call

`Call.close` is the only place a call is finished or released. The chat route builds the `Call` and registers `call.close` with the middleware, which runs all registered callbacks when the request is over, however it ended. `close` closes the relay and upstream response, waits for a running admit, then either releases the usage slot (never admitted) or queues the row and settles limits (once, with `client_cancelled` if nothing else set a status).

### Usage queue

Before admit, a request reserves a slot (`UsageWriter.reserve`). If unwritten rows plus held slots are already `USAGE_BUFFER_MAX`, it gets 503 `usage_backlog_full`. This is back-pressure: with Postgres down, new requests are refused rather than run unrecorded. It also caps in-flight requests per process. The writer inserts batches with `ON CONFLICT (request_id) DO NOTHING` and retries with backoff. `/metrics` shows `gateway_usage_slots_held` (0 when idle) and `gateway_usage_rows_unwritten`.

### Observability

One JSON log line per output line, with the request id. One access line per chat request. No prompt or answer text, and only the key prefix, is logged. Metrics have no key or user labels. `/metrics` needs `METRICS_TOKEN` as a bearer when set. The public `/v1/status` shows the running version (the commit's first 7 characters, from `GIT_SHA`) and, per provider, only name, health and last seen. `gateway_build_info{version}` on `/metrics` carries the same version. The client's `X-Request-Id` (checked against `^[A-Za-z0-9._:-]{1,64}$`, else replaced) goes to the provider and onto every log line.

## Where it runs

One Oracle Cloud Always Free VM (VM.Standard.A1.Flex, arm64, Ubuntu 24.04) runs both of my services with Docker Compose, as two Compose projects. The gateway project (`/srv/gateway`) has the gateway, its Postgres and Redis, Caddy, Prometheus, Grafana, Alertmanager and the monitoring exporters ([OBSERVABILITY.md](OBSERVABILITY.md)). The Diablo project (`/srv/diablo`) has the Diablo app, its Postgres and Qdrant. One Caddy, from the gateway project, serves both public host names with Let's Encrypt certificates: https://gateway-raghav.duckdns.org and https://diablo-raghav.duckdns.org.

```mermaid
flowchart LR
  U[Visitors] -->|HTTPS 443| C
  subgraph VM[Oracle Cloud VM, arm64, Docker Compose]
    C[Caddy, gateway project]
    subgraph G[gateway project]
      GW[gateway] --> PG1[(Postgres)]
      GW --> R[(Redis)]
      P[Prometheus] --> GF[Grafana]
      P --> AM[Alertmanager]
    end
    subgraph D[diablo project]
      DB[diablo app] --> PG2[(Postgres)]
      DB --> Q[(Qdrant)]
    end
    C -->|gateway host| GW
    C -->|diablo host| DB
    DB -->|caddy:8081| C
    P -.->|scrape| GW
    P -.->|monitor network| DB
  end
  GW -->|HTTPS| HF[Hugging Face router]
```

- **Request path.** Visitor, then Caddy, then the Diablo app, then `caddy:8081`, then the gateway, then the Hugging Face router. Diablo does not call the gateway directly. The gateway is not on the `edge` network; Diablo reaches it through a second Caddy listener, `caddy:8081` (see the end of the `Caddyfile`), which publishes no host port. That way the gateway only sees Caddy's address and the `X-Forwarded-For` header that Caddy writes (`TRUST_X_FORWARDED_FOR` is forced on in `docker-compose.prod.yml`), not one a container made up. `/metrics` answers 404 on both Caddy listeners.
- **Networks.** `edge` has Caddy and the Diablo app only. `monitor` has Prometheus and the Diablo app only, so Prometheus can scrape `diablo:8200`. Each project also has its own default network. Postgres, Redis and the gateway are on the gateway project's default network only.
- **Ports.** Only 22, 80 and 443 answer from outside. From outside I checked that 3001, 9090, 5432, 6379, 6333, 8100 and 8200 are closed. Prometheus, Grafana and Alertmanager are bound to 127.0.0.1; the exporters, Loki and Alloy publish no host ports. Caddy passes one public Grafana dashboard on under `/grafana` and answers 404 for the rest of Grafana.
- **Models.** Only the Hugging Face router is a provider on the VM (`providers.prod.yaml`). Sasta Ollama runs only on my Mac and is not deployed. Diablo's own Hugging Face fallback is off on the VM, so if the gateway is down the chat answers `model_unavailable`.
- **The same picture in Diablo's repo:** [ARCHITECTURE.md](https://github.com/Raghavendra1729-cell/Diablo/blob/main/docs/ARCHITECTURE.md#where-it-runs).
