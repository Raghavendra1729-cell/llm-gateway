# Architecture

How the gateway works inside, and where it runs. The reasons are in [DECISIONS.md](DECISIONS.md), how a commit gets onto the server is in [DEPLOYMENT.md](DEPLOYMENT.md), and what to do when something is wrong is in [OPERATIONS.md](OPERATIONS.md).

## The path of one request

```mermaid
flowchart TD
    A["Chat request:<br/>is the key good?"]
    A -->|"no"| E1["401"]
    A -->|"yes"| R["Router: providers<br/>of the alias that fit<br/>and are usable"]
    R -->|"unknown model,<br/>or none usable"| E2["400 or 503"]
    R --> Q["Reserve a place in<br/>the usage queue"]
    Q -->|"queue full"| E3["503"]
    Q --> L["Admit: one Lua<br/>script checks<br/>requests, tokens,<br/>budget and user"]
    L -->|"over a limit,<br/>or Redis unsure"| E4["429 or 503"]
    L --> P["Call a provider"]
    P -->|"it answers"| S["Relay the answer"]
    P -->|"it fails before<br/>the first chunk"| N{"Another<br/>target?"}
    N -->|"yes"| P
    N -->|"no: error of<br/>the last failure"| CL
    S --> CL["Call.finish: queue<br/>the usage row and<br/>settle the limits"]
    CL -->|"background writer,<br/>in batches"| PG[("Postgres")]
```

An alias is the model name a caller asks for, like `main`. It stands for a list of providers, each with its own model. The router runs before the queue and the limits, so a request for an unknown model or with no usable provider uses no quota. A request tries at most `MAX_TRIES` (3) providers.

### The parts

| Part | What it does |
|---|---|
| `app/api/` | Routes: read the request, call a service, shape the response |
| `app/services/` | The logic, one module per job (below) |
| `app/clients/`, `app/repositories/`, `app/db/` | The connections to providers, Redis and Postgres, the SQL queries, and the numbered migrations that run when the gateway starts |
| `admin-ui/` | React and TypeScript: the public page and the admin pages, served by the gateway at `/dashboard` |
| `mock_provider/` | A fake OpenAI-style provider for the tests, the load tests and the public example |
| `scripts/`, `ops/`, `monitoring/`, `loadtest/` | Deploy, backup and setup scripts, the monitoring config, the k6 scripts and their results |

The modules in `app/services/`:

- `auth` checks keys, `router` turns an alias into usable providers.
- `limiter` and its Lua scripts hold the limits and the budget, `tokens` makes the estimates.
- `chat` is the life of one call. `proxy` calls the provider, fails over and relays the stream, `sse` reads the stream events.
- `status`, `health` and `breaker` keep the state of the providers.
- `usage` and `refusals` write to Postgres in the background, `metrics` holds the Prometheus series.
- `demo`, `sim` and `ttl_cache` serve the public example.

### Stores

| Store | Holds | Why |
|---|---|---|
| Postgres | keys, usage records, refused counts, provider events, the last example run | Must survive restarts |
| Redis | rate limit buckets, daily budget counters, key cache | Fast and atomic; losing it is acceptable |
| Process memory | provider health, breaker state, usage queue, refusal counters, the buckets for when Redis is down | Per copy of the gateway |
| YAML file | providers, aliases, capabilities | Changes rarely, reviewed in git |

### When a part fails

#### A provider

Before the first chunk, every failure of a provider moves the request to the next one. The table says what else happens.

| The provider | Breaker | Also |
|---|---|---|
| Refuses the connection, times out, answers 5xx or something broken | Counts it | |
| Answers 429 | Untouched | If nothing else is left, the client gets the 429 with its `Retry-After` |
| Answers 401, 402 or 403 | Untouched | Marked down until I enable it again or restart the gateway |
| Answers 404 or another 4xx | Untouched | A 404 is logged as an error (wrong model or URL) |
| Has all 500 connections in use for 1 s | Untouched | If nothing else is left, 503 `no_provider_available` with `Retry-After` |

- **It never answers.** The attempt fails at `timeout_s`, for a stream at `first_token_timeout_s`.
- **It fails after the first chunk.** The client gets an error event, then `[DONE]`. The partial usage is recorded with the status `stream_error`. There is no retry.
- **All of them fail.** The last failure decides: 504 for a timeout, 429 for rate limiting, 503 when all its connections were in use, `upstream_rejected` with the provider's status when it refused the request itself (a 400 for example), and 502 for everything else.
- **None is usable.** 503 `no_provider_available`, no quota spent.

#### Something else

| What breaks | What happens |
|---|---|
| Client disconnects | The provider call is cancelled, status `client_cancelled`. The key still pays ([Admission and settle](#admission-and-settle)) |
| Redis refuses connections | Buckets in this process take over, without the daily budget |
| Redis times out | 503 `limiter_unavailable` with `Retry-After` ([When Redis refuses or hangs](#when-redis-refuses-or-hangs)) |
| Postgres down, checking a key | Cached keys work while they last, else 503 `auth_unavailable` |
| Postgres down, writing usage | Rows wait in the queue. When it is full, 503 `usage_backlog_full` |
| Gateway stops | Open streams are cancelled after 10 s. Their rows, the usage queue and the refusal counters are written |

What is only in memory does not survive a kill.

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
        text detail "nullable, unused"
        timestamptz created_at
    }
```

Providers have no table: `provider` is a name from the providers file. `usage_records` has indexes on (key_id, created_at), client_request_id and created_at. `last_demo_runs` has the last finished example run of the public page.

### Redis keys

| Key | Value |
|---|---|
| `key:{hmac}` ([why an HMAC](DECISIONS.md#d6-key-cache-in-redis-with-hmac-names-and-a-revoke-tombstone)) | the key record as JSON for 60 s (`KEY_CACHE_TTL_S`), or `revoked`, or `unknown` for 10 s when there is no such key |
| `rl:req:{key_id}`, `rl:tok:{key_id}` | the buckets for requests and tokens |
| `rl:user:{key_id}:{h}` | the request bucket of one user inside a key |
| `budget:{key_id}:{yyyymmdd}` | tokens used today, expires after 48 hours |
| `rl:admin:{address}` | failed admin logins from one address |
| `demo:*` | the limits of the public example ([API.md](API.md#public-no-auth)) |

### Keys

A key is `gw_` plus a random string. Only its sha256 is stored, plus a 10 character prefix for display. The full key is shown once.

```mermaid
flowchart TD
    T["Bearer token"]
    T -->|"gw_ plus<br/>32 characters"| C["Redis:<br/>GET key:{hmac}"]
    T -->|"any other shape"| N1["401<br/>invalid_api_key"]
    C -->|"key record"| OK["Go on with<br/>the key's limits"]
    C -->|"no entry,<br/>or no Redis"| P["Postgres: api_keys<br/>by key_hash"]
    C -->|"revoked<br/>or unknown"| N2["401<br/>invalid_api_key"]
    P -->|"active"| S["SET NX the<br/>record, 60 s"]
    P -->|"cannot be read"| E["503<br/>auth_unavailable"]
    P -->|"no such key"| U["SET NX<br/>unknown, 10 s"]
    P -->|"inactive"| N3["401<br/>invalid_api_key"]
    S --> OK
    U --> N3
```

Most requests take the short way through Redis. Wrong tokens cost little: a bad shape is refused before Redis or Postgres is asked, and an unknown key is remembered for 10 seconds.

When a key is turned off, the gateway writes `revoked` over the cached record. Only deleting it would lose this race, where a lookup has already read the key as active:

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
    Note over L,R: The next lookup finds<br/>revoked and answers 401
```

After a plain delete, the late `SET NX` would have put the active record back for 60 seconds. When a limit changes, the record is only deleted, so in the same race the old limit can stay for up to 60 seconds.

### Admission and settle

The admit script checks four limits together. It takes from all of them, or from none and says which one was full:

- **Requests:** a bucket of the key's rpm that refills at rpm/60 per second. A request costs 1.
- **Tokens:** a bucket of the key's tpm that refills at tpm/60 per second. A request costs its estimate.
- **Daily budget:** a counter. It passes if used + estimate is at most the daily limit. The day is the UTC date.
- **User:** only if the request has a `user` and the key has `user_rpm_limit`. A bucket that counts requests, not tokens.

The buckets use the clock of Redis, so several copies of the gateway would agree on the refill.

The estimate is the characters of the whole body divided by 4, plus `max_tokens` times `n`. An estimate bigger than the key's tpm or daily budget gets a 400, because it could never pass.

Settle runs once per call and corrects the tokens and the budget from the estimate to the actual number:

| How the call ended | What the key pays |
|---|---|
| With an answer, whole or cut in the middle | The usage from the provider, else an estimate from the characters |
| The client left before the relay started | The whole reservation |
| Every provider that was tried failed | 0 tokens, the request still counts |
| No provider was tried | Nothing, the request is given back too |

A call that was admitted without Redis, or that ends while Redis is away, is not settled.

### When Redis refuses or hangs

The gateway falls back to its own buckets only when Redis cannot have run the script ([why](DECISIONS.md#d3-redis-down-or-slow-fall-back-only-when-it-refused)).

```mermaid
flowchart TD
    A["Limiter.admit"] --> G{"Is Redis being<br/>skipped?"}
    G -->|"yes, it was down"| F["Buckets in<br/>this process"]
    G -->|"no"| L["Run admit.lua<br/>in Redis"]
    G -->|"yes, it was unsure"| U["503<br/>limiter_unavailable"]
    L -->|"it answers"| D["Admitted, or 429"]
    L -->|"refused, or<br/>host not found"| Q{"Unsure failure<br/>in the last<br/>REDIS_RETRY_S?"}
    L -->|"timeout, dropped<br/>connection, other"| U
    Q -->|"no"| F
    Q -->|"yes"| U
```

- The buckets in this process allow at most `FALLBACK_RPM` (10) requests a minute and the key's tpm. They do not check the daily budget.
- Every failure makes the gateway skip Redis for `REDIS_RETRY_S` (5 s). Then one request tries it again while the others keep skipping.

Both ways happened when I stopped Redis under load ([load-test.md](load-test.md#failure-runs-15-december-2026)).

### Router, health, breaker

The router takes the providers of the alias in order, drops those that do not support what the request uses, and keeps the usable ones: enabled, not down, breaker allows. The state is checked again before each attempt.

**Health.** A background task pings each health URL every `HEALTH_INTERVAL_S` (5 s). Two failures in a row mark a provider down, one success marks it up. These changes and those of the breaker are written to `provider_events`. Hugging Face has no health URL, so only the breaker or a credential error takes it out.

**Breaker,** one per provider (the numbers are `BREAKER_FAILURES`, `BREAKER_WINDOW_S` and `BREAKER_COOLDOWN_S`):

```mermaid
stateDiagram-v2
    [*] --> CLOSED
    CLOSED --> OPEN: 5 failures in 30 s
    OPEN --> HALF_OPEN: after 20 s, one trial request
    HALF_OPEN --> CLOSED: trial succeeds (a stream only when it reaches DONE)
    HALF_OPEN --> OPEN: trial fails
    HALF_OPEN --> HALF_OPEN: no verdict (429, 4xx, client left)
```

A trial without a verdict leaves its place to the next request. The outcome of a request that started before the last change is ignored, so a slow one cannot close a breaker that opened meanwhile.

### Failover and relay

Failover is allowed only before the first chunk goes to the client. For a stream the gateway pulls the first chunk before it starts the response, so the headers name the provider that really answered. This is a stream whose first provider fails:

```mermaid
sequenceDiagram
    participant C as Client
    participant G as Gateway
    participant A as First provider
    participant B as Second provider
    C->>G: POST, stream true
    Note over G: key checked, two<br/>usable targets, slot<br/>and limits reserved
    G->>A: attempt 1
    A--xG: 5xx, or no event in time
    Note over G: breaker counts<br/>a failure
    G->>B: attempt 2
    B-->>G: first event
    G-->>C: 200 and the first event
    loop until [DONE]
        B-->>G: next event
        G-->>C: the same event
    end
    Note over G: Call.close, Call.finish:<br/>one usage row,<br/>limits settled
```

There is one reservation and one usage row, whatever the number of attempts.

- **Time limits.** `first_token_timeout_s` covers connect, headers and the first event. `timeout_s` limits a whole non-streaming call, and for a stream the wait between two chunks. `STREAM_MAX_SECONDS` limits the whole stream.
- **An error inside a 200** is judged by its type: a fault of the provider counts like a 5xx, one that the request caused like a 4xx.
- **No large buffer.** The relay reads the next chunk only after the client took the one before.
- **Usage.** The gateway asks the provider for it (`stream_options.include_usage`) and reads it while it passes the events on. Without it the tokens are estimated from the characters, and `tokens_estimated` is true.
- **Status.** A stream is `ok` only after `[DONE]`.
- **`ttft_ms`** is the time to the first chunk with content, tool calls or reasoning, not the role chunk.

### Usage queue and the end of a call

Before admit, a request reserves a place in the queue. If unwritten rows plus reserved places are already `USAGE_BUFFER_MAX` (1000), it gets 503 `usage_backlog_full`. A background writer inserts the rows in batches and retries. A row that comes twice is ignored, because `request_id` is unique.

One function, `Call.close`, ends every call. It closes the provider's stream, and then either gives the place back (never admitted) or queues the row and settles the limits. An answer without streaming is settled a moment earlier, by `Call.finish`, because its headers say what is left of the limit. The middleware runs `Call.close` when the request is over, however it ended. The chat route also watches for a client that leaves, because Starlette does not cancel a handler then.

## Where it runs

One free Oracle Cloud VM (arm64, 2 cores, 12 GB) runs both of my services with Docker Compose, as two Compose projects. One Caddy, from the gateway project, serves both public host names.

```mermaid
flowchart TB
    U["Visitors"] -->|"HTTPS"| C
    subgraph D["diablo project"]
        DB["diablo app"]
        DB --> PG2[("Postgres")]
        DB --> QD[("Qdrant")]
    end
    subgraph G["gateway project"]
        C["Caddy"]
        C -->|"gateway host"| GW["gateway"]
        C -->|"/grafana,<br/>one dashboard"| M["Monitoring stack"]
        GW --> PG1[("Postgres")]
        GW --> R[("Redis")]
    end
    C -->|"diablo host"| DB
    DB -->|"model calls,<br/>through caddy:8081"| GW
    GW -->|"HTTPS"| HF["Hugging Face<br/>router"]
```

The monitoring has its own picture in [OBSERVABILITY.md](OBSERVABILITY.md#how-it-is-wired), and Diablo's side is in [its ARCHITECTURE.md](https://github.com/Raghavendra1729-cell/Diablo/blob/main/docs/ARCHITECTURE.md#where-it-runs).

- **`caddy:8081`** is a second Caddy listener without a host port. Diablo comes in through it, so the gateway sees the address that Caddy writes into `X-Forwarded-For`, not one a container made up.
- **Networks.** `edge` has only Caddy and the Diablo app, `monitor` only Prometheus and the Diablo app. Postgres, Redis and the gateway are on the gateway project's own network.
- **Ports.** Only 22, 80 and 443 answer from outside. Prometheus, Grafana and Alertmanager listen on 127.0.0.1, and nothing else publishes a port. `/metrics` answers 404 on both Caddy listeners.
- **Models.** Real requests go to the Hugging Face router, the public example to the simulated providers. Sasta Ollama runs only on my Mac. If the gateway is down, Diablo's chat answers `model_unavailable`.
