# Architecture

How the gateway works inside, and where it runs. How a commit gets onto the server is in [DEPLOYMENT.md](DEPLOYMENT.md), monitoring in [OBSERVABILITY.md](OBSERVABILITY.md), and what to do when something is wrong in [OPERATIONS.md](OPERATIONS.md).

## The path of one request

```mermaid
flowchart TD
    C["POST /v1/chat/completions"] --> A["Auth: key from the Redis cache,<br/>else from Postgres"]
    A -->|"bad key"| E1["401"]
    A --> R["Router: providers of the alias that can<br/>do what the request needs and are usable"]
    R -->|"unknown model, or none usable"| E2["400 or 503"]
    R --> Q["Reserve a place in the usage queue"]
    Q -->|"queue full"| E3["503"]
    Q --> L["Admit: one Lua script checks requests,<br/>tokens, budget and the user's limit"]
    L -->|"over a limit, or Redis unsure"| E4["429 or 503"]
    L --> P["Call a provider"]
    P -->|"failed before the first chunk:<br/>next provider, at most MAX_TRIES"| P
    P -->|"all failed"| E5["error of the last failure"]
    P --> S["Relay the answer"]
    S --> CL["Call.close: queue the usage row,<br/>settle the limits by real usage"]
    E5 --> CL
    CL --> W["Background writer, in batches"]
    W --> PG[("Postgres")]
```

The router runs before the queue and the limits, so a request for an unknown model or with no usable provider takes no slot, uses no quota and is not counted as refused. A failure before the first chunk moves on to the next target the router picked, at most `MAX_TRIES` in all; a target that stopped being usable in the meantime is skipped.

### The parts

| Part | Responsibility |
|---|---|
| `app/api/` | Routes: read the request, call a service, shape the response. `chat.py` also watches for a client that leaves, because Starlette does not cancel a handler then |
| `app/services/` | The logic. `auth` (keys), `router` (alias to usable providers), `limiter` and its Lua scripts, `proxy` (provider call, failover, stream relay), `sse` (reads stream events), `chat` (the life of one call), `usage` and `refusals` (writers), `status`, `health` and `breaker` (provider state), `demo` and `sim` (the public example) |
| `app/clients/` | One HTTP client with a connection pool per provider address, the Redis client, the Postgres pool |
| `app/repositories/` | The SQL queries |
| `app/db/` | Numbered SQL migrations, applied when the gateway starts |
| `admin-ui/` | React and TypeScript: the public page and the admin pages, served by the gateway at `/dashboard` |
| `mock_provider/` | A fake OpenAI-style provider for the tests, the load tests and the public example |
| `scripts/`, `ops/`, `monitoring/`, `loadtest/` | Deploy, backup and setup scripts, the deploy key's command, Prometheus, Grafana, Loki and Alloy config, k6 scripts and results |

### Stores

| Store | Holds | Why |
|---|---|---|
| Postgres | keys, usage records, refused counts, provider events | Must survive restarts; unique request id |
| Redis | rate limit buckets, daily budget counters, key cache | Fast and atomic; losing it is acceptable |
| Process memory | provider health, breaker state, disable flags, usage queue, refusal counters, Redis-down fallback buckets | Per copy of the gateway |
| YAML config | providers, aliases, capabilities | Changes rarely, reviewed in git |

### When a part fails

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
| All connections to a provider are in use (500 per provider, 1 s wait) | Next target, breaker untouched. If nothing else is left, 503 `no_provider_available` with `Retry-After` |
| All targets fail | The last failure decides: 502, 504 for a timeout, 429 for rate limiting, the provider's 4xx for a rejection |
| No usable provider | 503 `no_provider_available`, no quota spent |
| Client disconnects | Upstream call cancelled, status `client_cancelled`. The reservation is kept once a provider had the request, refunded if none did |
| Redis refuses connections | Local buckets: requests capped at `FALLBACK_RPM`, the key's tpm, no budget check. Redis is skipped for `REDIS_RETRY_S` |
| Redis times out | 503 `limiter_unavailable` with `Retry-After`, Redis skipped for `REDIS_RETRY_S` |
| Postgres down | Auth uses cached keys while they last, else 503 `auth_unavailable`. Usage rows wait in the queue. Queue full gives 503 `usage_backlog_full` |
| Gateway stops | Open streams are cancelled after 10 s, their rows written, usage queue and refusal counters flushed. What is only in memory does not survive a kill |

Requests refused at admission (rate limit, user limit, budget, limiter unavailable, usage queue full) are counted per minute, key and reason in `refused_requests`. They write no usage row.

## Details

### Tables

- `api_keys`: id, name, key_hash (unique), key_prefix, rpm_limit, tpm_limit, daily_tokens, user_rpm_limit (nullable), active, created_at.
- `usage_records`: id, request_id (unique, made by the gateway), client_request_id, key_id, alias, provider, model, prompt_tokens, completion_tokens, tokens_estimated, status, failovers, ttft_ms, total_ms, gateway_ms, created_at. Indexes on (key_id, created_at), client_request_id and created_at.
- `refused_requests`: minute, key_id, status, count. Primary key (minute, key_id, status). Counters and not rows ([D15](DECISIONS.md#d15-refused-requests-are-counters-not-rows)).
- `provider_events`: id, provider, event, detail, created_at.
- `schema_migrations`: names of applied migrations.

Counters are held in process and written with one upsert every `REFUSALS_FLUSH_S` (5 s). If the write fails they stay in memory and are retried. They are flushed on shutdown.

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

The `key:` name is HMAC-SHA256 of the sha256 of the key, with the secret `KEY_CACHE_SECRET` (random per process when empty, so set it when several processes share Redis). Someone who writes a record into Redis cannot place it under a token they choose. Redis is published on 127.0.0.1 only, and on no host port on the server. Breaker and health state are not in Redis.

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

Failover is allowed only before the first chunk goes to the client. For a stream the proxy pulls the first chunk before it starts the response, so the headers name the provider that really answered. `first_token_timeout_s` covers connect, headers and the first event; `timeout_s` is the time limit for a whole non-streaming call, and for a stream the idle time between chunks.

The relay forwards upstream SSE lines as they arrive without re-serialising them; it parses a copy to read usage. It reads upstream only after the client took the previous chunk, so nothing is buffered without bound. The gateway sets `stream_options.include_usage`; without provider usage, tokens are estimated from the characters of content, reasoning and tool calls, and `tokens_estimated` is true. `ok` is set only after `[DONE]`; an unexpected end is `stream_error`. `STREAM_MAX_SECONDS` is a limit, checked before each new chunk is read. `ttft_ms` is the time to the first chunk with content, tool calls or reasoning, not the role chunk.

### Who ends a call

`Call.close` is the only place a call is finished or released. The chat route builds the `Call` and registers `call.close` with the middleware, which runs all registered callbacks when the request is over, however it ended. `close` closes the relay and upstream response, waits for a running admit, then either releases the usage slot (never admitted) or queues the row and settles limits (once, with `client_cancelled` if nothing else set a status).

### Usage queue

Before admit, a request reserves a slot (`UsageWriter.reserve`). If unwritten rows plus held slots are already `USAGE_BUFFER_MAX`, it gets 503 `usage_backlog_full`. This is back-pressure: with Postgres down, new requests are refused rather than run unrecorded. It also caps in-flight requests per process. The writer inserts batches with `ON CONFLICT (request_id) DO NOTHING` and retries with backoff. `/metrics` shows `gateway_usage_slots_held` (0 when idle) and `gateway_usage_rows_unwritten`.

## Where it runs

One free Oracle Cloud VM (arm64, 2 cores, 12 GB) runs both of my services with Docker Compose, as two Compose projects. The gateway project (`/srv/gateway`) has the gateway, its Postgres and Redis, Caddy, and the whole monitoring stack ([OBSERVABILITY.md](OBSERVABILITY.md)). The Diablo project (`/srv/diablo`) has the Diablo app, its Postgres and Qdrant. One Caddy, from the gateway project, serves both public host names with Let's Encrypt certificates: https://gateway-raghav.duckdns.org and https://diablo-raghav.duckdns.org.

```mermaid
flowchart LR
    U["Visitors"] -->|"HTTPS 443"| C
    subgraph VM["Oracle Cloud VM, Docker Compose"]
        subgraph G["gateway project"]
            C["Caddy"] -->|"gateway host, and caddy:8081<br/>for Diablo"| GW["gateway"]
            GW --> PG1[("Postgres")]
            GW --> R[("Redis")]
            P["Prometheus"] -.->|"scrapes"| GW
            P --> AM["Alertmanager"]
            GF["Grafana"] --> P
            GF --> LO[("Loki")]
            AL["Alloy: logs of all containers"] --> LO
            C -->|"/grafana, one dashboard"| GF
        end
        subgraph D["diablo project"]
            DB["diablo app"] --> PG2[("Postgres")]
            DB --> QD[("Qdrant")]
        end
        C -->|"diablo host"| DB
        DB -->|"model calls to caddy:8081"| C
        P -.->|"scrapes"| DB
    end
    GW -->|"HTTPS"| HF["Hugging Face router"]
```

- **A question to Diablo** goes visitor, Caddy, Diablo, `caddy:8081`, gateway, Hugging Face router. Diablo reaches the gateway through a second Caddy listener that publishes no host port. That way the gateway only sees Caddy's address and the `X-Forwarded-For` header that Caddy writes (`TRUST_X_FORWARDED_FOR` is forced on in `docker-compose.prod.yml`), not one a container made up. `/metrics` answers 404 on both Caddy listeners.
- **Networks.** `edge` has Caddy and the Diablo app only. `monitor` has Prometheus and the Diablo app only, so Prometheus can scrape `diablo:8200`. Each project also has its own default network. Postgres, Redis and the gateway are on the gateway project's default network only.
- **Ports.** Only 22, 80 and 443 answer from outside. Prometheus, Grafana and Alertmanager are bound to 127.0.0.1; the exporters, Loki and Alloy publish no host ports. Caddy passes one public Grafana dashboard on under `/grafana` and answers 404 for the rest of Grafana.
- **Models.** The Hugging Face router is the provider for real requests on the VM (`providers.prod.yaml`); the simulated ones answer the public example. Sasta Ollama runs only on my Mac. Diablo's own Hugging Face fallback is off on the VM, so if the gateway is down the chat answers `model_unavailable`.
- **The same picture in Diablo's repo:** [ARCHITECTURE.md](https://github.com/Raghavendra1729-cell/Diablo/blob/main/docs/ARCHITECTURE.md#where-it-runs).
