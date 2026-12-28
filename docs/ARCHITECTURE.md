# Architecture

How the gateway works inside, and where it runs. How a commit gets onto the server is in [DEPLOYMENT.md](DEPLOYMENT.md), monitoring in [OBSERVABILITY.md](OBSERVABILITY.md), and what to do when something is wrong in [OPERATIONS.md](OPERATIONS.md).

## The path of one request

```mermaid
flowchart TD
    A["POST /v1/chat/completions<br/>Auth: is the key good?"]
    A -->|"no"| E1["401"]
    A -->|"yes"| R["Router: providers of the alias<br/>that fit and are usable"]
    R -->|"unknown model,<br/>or none usable"| E2["400 or 503"]
    R --> Q["Reserve a place in<br/>the usage queue"]
    Q -->|"queue full"| E3["503"]
    Q --> L["Admit: one Lua script checks<br/>requests, tokens, budget, user"]
    L -->|"over a limit,<br/>or Redis unsure"| E4["429 or 503"]
    L --> P["Call a provider"]
    P -->|"failed before the first chunk:<br/>next provider"| P
    P --> S["Relay the answer"]
    P -->|"all failed: error<br/>of the last failure"| CL
    S --> CL["Call.finish: queue the usage row,<br/>settle the limits by real usage"]
    CL -->|"background writer,<br/>in batches"| PG[("Postgres")]
```

The router runs before the queue and the limits, so a request for an unknown model or with no usable provider takes no slot, uses no quota and is not counted as refused. A failure before the first chunk moves on to the next target the router picked, at most `MAX_TRIES` in all; a target that stopped being usable in the meantime is skipped. The same path message by message, for a stream that fails over, is under [Failover and relay](#failover-and-relay).

### The parts

| Part | Responsibility |
|---|---|
| `app/api/` | Routes: read the request, call a service, shape the response |
| `app/services/` | The logic, one module per job (below) |
| `app/clients/` | One HTTP client with a connection pool per provider address, the Redis client, the Postgres pool |
| `app/repositories/` | The SQL queries |
| `app/db/` | Numbered SQL migrations, applied when the gateway starts |
| `admin-ui/` | React and TypeScript: the public page and the admin pages, served by the gateway at `/dashboard` |
| `mock_provider/` | A fake OpenAI-style provider for the tests, the load tests and the public example |
| `scripts/`, `ops/` | Deploy, backup and setup scripts, the deploy key's command |
| `monitoring/` | Prometheus, Grafana, Loki and Alloy config |
| `loadtest/` | k6 scripts and results |

The route in `app/api/chat.py` also watches for a client that leaves, because Starlette does not cancel a handler then. The modules in `app/services/`:

- `auth` checks keys, `router` turns an alias into usable providers.
- `limiter` and its Lua scripts hold the limits and the budget, `tokens` makes the estimates.
- `chat` is the life of one call. `proxy` calls the provider, fails over and relays the stream, `sse` reads the stream events.
- `status`, `health` and `breaker` keep the state of the providers.
- `usage` and `refusals` write to Postgres in the background, `metrics` holds the Prometheus series.
- `demo`, `sim` and `ttl_cache` serve the public example.

### Stores

| Store | Holds | Why |
|---|---|---|
| Postgres | keys, usage records, refused counts, provider events, the last example run | Must survive restarts; unique request id |
| Redis | rate limit buckets, daily budget counters, key cache | Fast and atomic; losing it is acceptable |
| Process memory | provider health, breaker state, disable flags, usage queue, refusal counters, Redis-down fallback buckets | Per copy of the gateway |
| YAML config | providers, aliases, capabilities | Changes rarely, reviewed in git |

### When a part fails

#### A provider

Before the first chunk, every failure of a provider moves the request to the next target. The table says what else happens.

| The provider | Breaker | Also |
|---|---|---|
| Refuses the connection, times out, answers 5xx or something broken | Counts it | |
| Answers 429 | Untouched | If nothing else is left, the client gets the 429 with its `Retry-After` |
| Answers 401, 402 or 403 | Untouched | Marked down until I enable it again, error logged |
| Answers 404 | Untouched | Error logged (wrong model or URL) |
| Answers another 4xx | Untouched | |
| Has all 500 connections in use for 1 s | Untouched | If nothing else is left, 503 `no_provider_available` with `Retry-After` |

- **It never answers.** The attempt fails at `timeout_s` (non-streaming) or `first_token_timeout_s` (streaming).
- **It is down.** Two failed health pings mark it down and the router skips it.
- **It rejects my credentials.** That is my misconfiguration. Health pings do not bring it back, only enabling it in the admin API or a restart does. This also works for a provider with no health URL.
- **It fails after the first chunk.** The client gets an error event, then `[DONE]`. The status is `stream_error` and the partial usage is recorded. There is no retry.
- **All targets fail.** The last failure decides: 502, 504 for a timeout, 429 for rate limiting, and for another 4xx `upstream_rejected` with the provider's status.
- **No provider is usable.** 503 `no_provider_available`, no quota spent.

#### Something else

| What breaks | What happens |
|---|---|
| Client disconnects | The provider call is cancelled, status `client_cancelled`. What the key pays is under [Admission and settle](#admission-and-settle) |
| Redis refuses connections | Buckets in this process: at most `FALLBACK_RPM` requests, the key's tpm, no budget check |
| Redis times out | 503 `limiter_unavailable` with `Retry-After` |
| Postgres down, checking a key | Cached keys work while they last, else 503 `auth_unavailable` |
| Postgres down, writing usage | Rows wait in the queue. When it is full, 503 `usage_backlog_full` |
| Gateway stops | Open streams are cancelled after 10 s and their rows written. The usage queue and the refusal counters are flushed |

After either Redis failure, Redis is skipped for `REDIS_RETRY_S` ([When Redis refuses or hangs](#when-redis-refuses-or-hangs)). What is only in memory does not survive a kill.

Requests refused at admission (rate limit, user limit, budget, limiter unavailable, usage queue full) are counted per minute, key and reason in `refused_requests`. They write no usage row.

## Details

### Tables

```mermaid
erDiagram
    api_keys ||--o{ usage_records : "key_id"
    api_keys ||--o{ refused_requests : "key_id"
    api_keys ||--o| last_demo_runs : "key_id"
    api_keys {
        uuid id PK
        text name
        text key_hash UK "sha256 of the key"
        text key_prefix
        int rpm_limit
        int tpm_limit
        int daily_tokens
        int user_rpm_limit "nullable"
        bool active
        timestamptz created_at
    }
    usage_records {
        bigserial id PK
        text request_id UK "made by the gateway"
        text client_request_id "nullable"
        uuid key_id FK
        text alias
        text provider "nullable"
        text model "nullable"
        int prompt_tokens
        int completion_tokens
        bool tokens_estimated
        text status
        int failovers
        int ttft_ms "nullable"
        int total_ms
        int gateway_ms
        timestamptz created_at
    }
    refused_requests {
        timestamptz minute PK
        uuid key_id PK, FK
        text status PK
        int count
    }
    last_demo_runs {
        uuid key_id PK, FK
        text run_id
        timestamptz started_at
        timestamptz finished_at
        float8[] refused_at "seconds after the start"
    }
    provider_events {
        bigserial id PK
        text provider
        text event
        text detail "nullable"
        timestamptz created_at
    }
```

The three lines are the only foreign keys. Providers have no table: `provider` in `usage_records` and `provider_events` is a name from the providers YAML file.

- `usage_records` has indexes on (key_id, created_at), client_request_id and created_at. `provider_events` has one on (provider, created_at).
- `refused_requests` holds counters and not rows ([D15](DECISIONS.md#d15-refused-requests-are-counters-not-rows)), so its primary key is all three columns: minute, key_id and status.
- `last_demo_runs` has the last finished example run of the public page. The usage rows of that run are kept until a newer run has finished ([API.md](API.md#public-no-auth)).
- `schema_migrations`, which is not in the picture, has the names of the applied migrations.

The refusal counters are held in process and written with one upsert every `REFUSALS_FLUSH_S` (5 s). If the write fails they stay in memory and are retried. They are flushed on shutdown.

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

The `key:` name is HMAC-SHA256 of the sha256 of the key, with the secret `KEY_CACHE_SECRET` (random per process when empty, so set it when several processes share Redis). Someone who writes a record into Redis cannot place it under a token they choose.

Redis is published on 127.0.0.1 only, and on no host port on the server. Breaker and health state are not in Redis.

### Keys

A key is `gw_` plus a random string. Only its sha256 is stored, plus a 10 character prefix for display. The full key is shown once.

```mermaid
flowchart TD
    T["Bearer token"] -->|"not gw_ plus<br/>32 characters"| N["401 invalid_api_key"]
    T --> C["Redis: GET key:{hmac}"]
    C -->|"key record"| OK["Go on with<br/>the key's limits"]
    C -->|"revoked or unknown"| N
    C -->|"no entry,<br/>or no Redis"| P["Postgres: api_keys<br/>by key_hash"]
    P -->|"active"| S["SET NX the record,<br/>60 s"] --> OK
    P -->|"no such key"| U["SET NX unknown,<br/>10 s"] --> N
    P -->|"inactive"| N
    P -->|"cannot be read"| E["503 auth_unavailable"]
```

Most requests take the short way through Redis. Wrong tokens cost little: a bad shape is refused before Redis or Postgres is asked, and an unknown key is remembered for 10 seconds. The 60 seconds are `KEY_CACHE_TTL_S`.

A change with PATCH removes the cached record, or writes a `revoked` tombstone when the key is now inactive. The tombstone is there for this race, where a lookup has already read the key as active:

```mermaid
sequenceDiagram
    participant L as Lookup
    participant R as Redis
    participant P as Postgres
    participant A as PATCH, active false
    L->>R: GET key:{hmac}
    R-->>L: no entry
    L->>P: read the key
    P-->>L: active
    A->>P: set active = false
    A->>R: SET revoked, without NX
    L->>R: SET NX the active record
    R-->>L: not set, the name is taken
    Note over L,R: The next lookup finds revoked and answers 401
```

With a plain delete instead of the tombstone, the late `SET NX` would have put the active record back for 60 seconds. The one request that was already in the lookup still goes through.

A limit change does delete, so a lookup that races with it can keep the old limits for up to 60 seconds. When Redis cannot be reached the PATCH answers 503 `cache_unavailable` instead of 200, because the old cached record would live on.

### Admission and settle

The admit script checks requests, tokens, the daily budget and the user bucket together.

- User bucket: only if the request has a `user` and the key has `user_rpm_limit`. Capacity user_rpm_limit, refill user_rpm_limit/60 per second, costs 1 per request (not tokens).
- Request bucket: capacity rpm, refill rpm/60 per second, costs 1.
- Token bucket: capacity tpm, refill tpm/60 per second, costs the estimate.
- Budget: a counter, passes if used + estimate is at most the daily limit. The budget day (in the key name) comes from the app clock in UTC; the buckets use Redis `TIME`, so several copies agree on refill.
- If all pass, it deducts all. If any fails, it deducts nothing and says which one and the retry-after.
- If the budget key does not exist it returns "seed needed", and the service sets it with `SET NX EX 172800` from today's sum in Postgres, then calls again.

The estimate is the characters of the whole body divided by 4, plus the completion cap times `n`. The cap is `max_tokens` (or `max_completion_tokens`), else `DEFAULT_MAX_TOKENS`, which is also sent upstream when the client sent none. An estimate bigger than the key's tpm or daily budget gets a 400.

Settle runs once per call, from `Call.finish`: `diff = actual - estimate`; the token bucket moves by -diff and the budget counter by +diff, never below 0. A non-streaming answer waits for it, so its header shows the settled value. What counts as actual depends on how the call ended:

```mermaid
flowchart LR
    E["How did the<br/>call end?"]
    E -->|"an answer, whole or<br/>cut in the middle"| A["Usage from the provider,<br/>else an estimate"]
    E -->|"client left before<br/>the relay started"| B["The whole<br/>reservation"]
    E -->|"every provider<br/>tried has failed"| F["0 tokens, the request<br/>still counts"]
    E -->|"no provider<br/>was tried"| D["0 tokens, the request<br/>is given back too"]
    A --> S["settle.lua"]
    B --> S
    F --> S
    D --> S
```

- The estimate for an answer without usage is the prompt estimate plus the output characters divided by 4.
- A client that hangs up before the relay started pays for the whole reservation on purpose: the provider may already be spending tokens, so leaving must not be a way around the limits ([D12](DECISIONS.md#d12-a-client-that-leaves-is-cancelled-upstream-but-still-pays)).
- When no provider was tried, the per-user allowance is given back with the request.
- Some calls are never settled: those admitted by the in-process fallback, those that end while Redis is being skipped, and a `limiter_unavailable` (the gateway cannot know whether Redis charged it).

### When Redis refuses or hangs

A refused connection and a timeout look alike to a caller, but they mean different things. After a refusal nothing can have run in Redis. After a timeout the script may still run, so using the fallback as well could let twice the limit through.

```mermaid
flowchart TD
    A["Limiter.admit"] --> G{"Is Redis being<br/>skipped?"}
    G -->|"no"| L["Run admit.lua<br/>in Redis"]
    G -->|"yes, it was down"| F["Buckets in<br/>this process"]
    G -->|"yes, it was unsure"| U["503<br/>limiter_unavailable"]
    L -->|"it answers"| D["Admitted, or 429"]
    L -->|"refused, or<br/>host not found"| Q{"Unsure failure in the<br/>last REDIS_RETRY_S?"}
    L -->|"timeout, dropped<br/>connection, other"| U
    Q -->|"no"| F
    Q -->|"yes"| U
```

- The buckets in this process allow at most `FALLBACK_RPM` requests a minute and the key's tpm. They do not check the daily budget.
- Every failure makes the gateway skip Redis for `REDIS_RETRY_S` (5 s). Then one request tries it again while the others keep skipping. `RedisGuard` in `app/clients/redis.py` keeps this state.
- In my load test, stopping Redis gave 503s for 5 seconds and the fallback after that ([load-test.md](load-test.md#failure-runs-15-december-2026)). The first failure there was an unsure one, so the gateway kept refusing until `REDIS_RETRY_S` had passed, also when later connections were refused outright.

The reasons are in [D3](DECISIONS.md#d3-redis-down-or-slow-fall-back-only-when-it-refused).

### Router, health, breaker

`targets_for(config, alias, status, used)` takes the alias entries in order, drops providers whose `supports` list lacks a capability the request uses, then keeps the usable ones (enabled, not down, breaker allows). If no provider in the alias supports what the request uses: 400 `invalid_request`. If none is usable: 503.

A request uses `tools` when `tools` or `functions` is non-empty, and `response_format` when it is anything but `{"type": "text"}`.

Health and breaker state live in one `ProviderStatus` per process. A request checks it again before each attempt, so a skipped provider does not use up a try.

Health: a background task pings each health URL every `HEALTH_INTERVAL_S`. Two failures in a row mark it down. One success marks it up. State changes write a `provider_events` row.

- A provider with no health URL (Hugging Face) starts as unknown, which routing treats as up, and is shown up after its first real answer (a streaming answer counts as a success only when it reaches `[DONE]`); only the breaker and a credential error take it out.
- A provider marked down for credentials ignores pings until it is enabled again.

Breaker, per provider:

```mermaid
stateDiagram-v2
    [*] --> CLOSED
    CLOSED --> OPEN: BREAKER_FAILURES failures within BREAKER_WINDOW_S
    OPEN --> HALF_OPEN: BREAKER_COOLDOWN_S passed, one trial allowed
    HALF_OPEN --> CLOSED: trial succeeds (a stream only when it reaches DONE)
    HALF_OPEN --> OPEN: trial fails
    HALF_OPEN --> HALF_OPEN: no verdict (429, 4xx, client left)
```

OPEN does not end by itself: the first request after the cooldown moves it to HALF_OPEN and is the trial. A trial without a verdict frees its place for the next request.

Each attempt gets a generation number. When the breaker changes state the generation moves on and an outcome with an old generation is ignored, so a slow request cannot close a breaker that opened after it started. The breaker takes a clock function so tests do not sleep.

### Failover and relay

`kind_of(status)` names each provider failure once: busy (429), credentials (401, 402, 403), not_found (404), rejected (other 4xx), fault (5xx, transport errors, timeouts, broken answers). `BREAKER_ACTION` and `failure_error` both read from it. Only faults count against the breaker. A 200 whose body or first event carries an `error` is classed by its type: provider-side is a fault, request-side is rejected.

Failover is allowed only before the first chunk goes to the client. For a stream the proxy pulls the first chunk before it starts the response, so the headers name the provider that really answered. `first_token_timeout_s` covers connect, headers and the first event; `timeout_s` is the time limit for a whole non-streaming call, and for a stream the idle time between chunks.

This is a stream whose first provider fails:

```mermaid
sequenceDiagram
    participant C as Client
    participant G as Gateway
    participant R as Redis
    participant A as First provider
    participant B as Second provider
    participant W as UsageWriter
    participant P as Postgres
    C->>G: POST, stream true
    Note over G: key checked, two usable targets
    G->>W: reserve a slot
    G->>R: admit.lua takes the estimate
    R-->>G: allowed
    G->>A: attempt 1
    A--xG: 5xx, or no event in time
    Note over G: breaker counts a failure
    G->>B: attempt 2
    B-->>G: first event
    G-->>C: 200 and the first event
    loop until [DONE]
        B-->>G: next event
        G-->>C: the same event
    end
    Note over G: Call.close, Call.finish
    G->>W: the usage row fills the slot
    par in the background
        G->>R: settle.lua corrects the estimate
    and
        W->>P: insert rows in batches
    end
```

The client gets nothing until the second provider has sent its first event. "In time" is `first_token_timeout_s`. The headers say `X-Gateway-Failovers: 1`, and there is one reservation and one usage row, whatever the number of attempts.

How the relay works:

- It forwards upstream SSE lines as they arrive without re-serialising them, and parses a copy to read usage.
- It reads upstream only after the client took the previous chunk, so nothing is buffered without bound.
- The gateway sets `stream_options.include_usage`; without provider usage, tokens are estimated from the characters of content, reasoning and tool calls, and `tokens_estimated` is true.
- `ok` is set only after `[DONE]`; an unexpected end is `stream_error`.
- `STREAM_MAX_SECONDS` limits the whole relay: each read from the provider gets only the time that is left.
- `ttft_ms` is the time to the first chunk with content, tool calls or reasoning, not the role chunk.

### Who ends a call

`Call.close` ends every call that is still open when the request is over. Only a complete non-streaming answer is finished earlier, in the handler, so that its header can show the settled limits.

The chat route builds the `Call` and registers `call.close` with the middleware, which runs all registered callbacks when the request is over, however it ended. `close` closes the relay and upstream response, waits for a running admit, then either releases the usage slot (never admitted) or queues the row and settles limits (once, with `client_cancelled` if nothing else set a status). For a call that is already finished it finds nothing left to do.

### Usage queue

Before admit, a request reserves a slot (`UsageWriter.reserve`). If unwritten rows plus held slots are already `USAGE_BUFFER_MAX`, it gets 503 `usage_backlog_full`. This is back-pressure: with Postgres down, new requests are refused rather than run unrecorded. It also caps in-flight requests per process. The writer inserts batches with `ON CONFLICT (request_id) DO NOTHING` and retries with backoff. `/metrics` shows `gateway_usage_slots_held` (0 when idle) and `gateway_usage_rows_unwritten`.

## Where it runs

One free Oracle Cloud VM (arm64, 2 cores, 12 GB) runs both of my services with Docker Compose, as two Compose projects. The gateway project (`/srv/gateway`) has the gateway, its Postgres and Redis, Caddy, and the whole monitoring stack ([OBSERVABILITY.md](OBSERVABILITY.md)). The Diablo project (`/srv/diablo`) has the Diablo app, its Postgres and Qdrant. One Caddy, from the gateway project, serves both public host names with Let's Encrypt certificates: https://gateway-raghav.duckdns.org and https://diablo-raghav.duckdns.org.

```mermaid
flowchart LR
    U["Visitors"] -->|"HTTPS 443"| C
    subgraph VM["Oracle Cloud VM, Docker Compose"]
        subgraph G["gateway project"]
            C["Caddy"] -->|"gateway host,<br/>and caddy:8081"| GW["gateway"]
            GW --> PG1[("Postgres")]
            GW --> R[("Redis")]
            C -->|"/grafana,<br/>one dashboard"| M["Monitoring stack"]
        end
        subgraph D["diablo project"]
            DB["diablo app"] --> PG2[("Postgres")]
            DB --> QD[("Qdrant")]
        end
        C -->|"diablo host"| DB
        DB -->|"model calls to<br/>caddy:8081"| C
    end
    GW -->|"HTTPS"| HF["Hugging Face router"]
```

The monitoring stack scrapes both apps and reads the logs of all containers. Its own picture is in [OBSERVABILITY.md](OBSERVABILITY.md#how-it-is-wired).

- **A question to Diablo** goes visitor, Caddy, Diablo, `caddy:8081`, gateway, Hugging Face router.
- **`caddy:8081`** is a second Caddy listener that publishes no host port. Because Diablo comes in through it, the gateway only sees Caddy's address and the `X-Forwarded-For` header that Caddy writes (`TRUST_X_FORWARDED_FOR` is forced on in `docker-compose.prod.yml`), not one a container made up. `/metrics` answers 404 on both Caddy listeners.
- **Networks.** `edge` has Caddy and the Diablo app only. `monitor` has Prometheus and the Diablo app only, so Prometheus can scrape `diablo:8200`. Each project also has its own default network. Postgres, Redis and the gateway are on the gateway project's default network only.
- **Ports.** Only 22, 80 and 443 answer from outside. Prometheus, Grafana and Alertmanager are bound to 127.0.0.1; the exporters, Loki and Alloy publish no host ports. Caddy passes one public Grafana dashboard on under `/grafana` and answers 404 for the rest of Grafana.
- **Models.** The Hugging Face router is the provider for real requests on the VM (`providers.prod.yaml`); the simulated ones answer the public example. Sasta Ollama runs only on my Mac. Diablo's own Hugging Face fallback is off on the VM, so if the gateway is down the chat answers `model_unavailable`.
- **The same picture in Diablo's repo:** [ARCHITECTURE.md](https://github.com/Raghavendra1729-cell/Diablo/blob/main/docs/ARCHITECTURE.md#where-it-runs).
