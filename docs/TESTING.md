# Testing

How I check that the gateway does what [REQUIREMENTS.md](REQUIREMENTS.md) says. Load, failure and shutdown numbers are in [load-test.md](load-test.md).

## Running the tests

```bash
docker compose up -d postgres redis
source .venv/bin/activate
pytest -q                                  # unit + integration, skips the 50-run check
pytest -q -m "not integration"             # no Docker needed
LIMIT_TEST_RUNS=50 pytest -q -m concurrency
pytest -q tests/integration/test_provider_killed.py -rP   # prints kill timings
```

The integration tests start the gateway and the mock providers as real HTTP servers inside the test process. They use their own database (`gateway_test`) and Redis database 15, so they do not touch the Compose data. To use other stores, set `TEST_PG_SERVER` (user:password@host:port), `TEST_DB` and `TEST_REDIS_URL` (see `tests/conftest.py`). Run one pytest session at a time: two sessions share that database and get in each other's way.

Dashboard:

```bash
cd admin-ui && npm ci
npm run lint && npm run typecheck && npx vitest run && npm run build
```

## What each part proves

| Requirement | Test | How |
|---|---|---|
| Every event of a stream is passed on | `test_chat.py`, `test_tokens_sse.py` | Streams from the mock end with `[DONE]`; the official `openai` Python client works against the gateway, both plain and streaming |
| Keys stored hashed, revoke works at once | `test_admin_keys.py`, `test_keys.py` | The full key is shown once and never listed again, lookups go by its sha256, a revoked key is refused on the next request, also when a lookup was in flight |
| Admin login | `test_admin_auth.py`, `test_admin_attempts.py`, `test_health.py` | Wrong keys are limited per address, right ones never are ([below](#admin-login-and-metrics)) |
| The rate limit is exact under concurrency | `test_concurrency.py` | 200 parallel requests against a key limit of 20 and a per-user limit of 5. Exactly the limit passes, plus at most what refilled during the burst |
| 429s name the limit | `test_limits.py` | Each limit has its own code or message, and a refused request takes nothing ([below](#limits-and-redis)) |
| Redis down or slow | `test_limits.py`, `test_redis_guard.py`, `test_tokens_sse.py` | Refused means the in-process buckets, slow means 503 ([below](#limits-and-redis)) |
| Daily budget | `test_limits.py`, `test_tokens_sse.py` | Rebuilt from Postgres after Redis loses its data; at UTC midnight a new budget key and the same day in Postgres |
| Usage rows are not lost on shutdown | `test_usage_writer.py` | Shutdown waits for a request that is still ending and for every queued row; transient errors are retried and a bad row is dropped alone |
| Every answered request has a usage row | `test_usage_slots.py`, `test_limits.py` | With Postgres locked, 10 requests in flight and a queue of 3, the extra ones get 503 `usage_backlog_full` and every 200 has its row |
| Queue slots are given back | `test_usage_slots.py`, `test_stream_abandon.py` | Each way a request ends frees its slot ([below](#usage-rows)) |
| Streams are charged for what was sent | `test_stream_abandon.py`, `test_usage.py` | A stream whose first send fails still writes its row; a client leaving mid-stream is charged for the text streamed, not the whole reservation |
| Postgres down | `test_keys.py` | A key that is not cached gets 503 `auth_unavailable` |
| Key changes with Redis down | `test_admin_keys.py`, `test_keys.py` | 503 `cache_unavailable`, and the revoke is still saved in Postgres; limits above the int4 column are a 400 |
| Usage totals match what was sent | `test_usage.py` | The token sums in Postgres equal exactly what the mock says it sent ([below](#usage-rows)) |
| Failover before the first byte only | `test_failover.py`, `test_routing.py`, `test_provider_killed.py`, `test_proxy.py` | Which failures move on, and which count for the breaker ([below](#failover)) |
| Killing a provider causes no client errors | `test_provider_killed.py` | A real mock subprocess is SIGKILLed while 8 workers send requests; every non-streaming request still succeeds |
| X-Request-Id reaches the provider | `test_chat.py` | The mock records the id it received |
| Client disconnect closes the upstream call | `test_cancel.py`, `test_stream_abandon.py` | The mock sees the cancel; the usage row says `client_cancelled` ([below](#usage-rows)) |
| Bad input is refused early | `test_bad_json_values.py`, `test_body_limit.py`, `test_system.py`, `test_limits.py`, `test_chat.py`, `test_config.py` | Body size, bad fields, unknown alias, broken config ([below](#bad-input)) |
| Refused requests are counted | `test_refusals.py` (unit and integration) | Each of the five statuses is counted per key and minute and listed by the admin API; other codes are ignored; a failed or cancelled flush keeps the counts |
| Graceful shutdown | `test_shutdown.py` | Stopping the gateway cancels an open stream, writes its `client_cancelled` row and flushes the usage queue |
| Upstream limits and timings | `test_upstream.py` | The default cap is sent when the client gives none, its own limit is passed unchanged; `ttft_ms` is the first content chunk, not the role chunk |
| Capability routing | `test_router.py`, `test_failover.py` | A provider without a used capability is skipped; if none has it the caller gets 400 naming it |
| Key cache cannot be planted | `test_admin_keys.py`, `test_keys.py` | Cached records are stored under an HMAC name, and a stale fill after a revoke is still refused |
| Provider credentials stay rejected | `test_health.py` | After 401, 402 or 403 a good health ping does not bring the provider back; enabling it again does |
| Breaker states | `test_breaker.py` | Opens, half-opens and closes on a fake clock; outcomes from before a state change are ignored |
| Hugging Face path | `test_hf_path.py`, `test_proxy.py` | The real `providers.yaml` with `HF_URL` pointed at a local stand-in ([below](#providers)) |
| Connected mode | `test_connected_mode.py` | `small`, and `main` while HF has no token, go to a stand-in Sasta ([below](#providers)) |
| Dashboard shell and deep links | `test_dashboard.py` | Deep links return the built `index.html`, static assets pass through, and a missing build returns 404 |
| Public example endpoints and demo runner | `test_public.py` | The public page shows example data only and always has the last finished run ([below](#the-public-example)) |
| Public stats database errors | `test_public_errors.py` | A database error on `/public/page` returns 503 `stats_unavailable` |
| Loopback-only simulated provider | `test_sim.py` | `/sim` answers loopback callers only and returns 404 to external callers or forged `X-Forwarded-For` headers |
| Public stats TTL cache | `test_ttl_cache.py` | TTL expiry, per-call TTL override, single-flight coalescing on parallel misses, failed loads not cached, and `max_entries` eviction |
| Prometheus alert rules | `monitoring/rules/tests/infrastructure_test.yml` | `promtool test rules` feeds made-up series to check `HostDiskFilling`, `HostDiskAlmostFull`, `SiteDown`, `ContainerRestarting`, `BackupStale`, `TargetDown` and `LogLinesDropped` |
| The measured numbers are the ones in the files | `test_measured.py` | The numbers on the page and in the README are computed again from the result files, and every result file is named in [load-test.md](load-test.md) |
| Keys page numbers | `test_admin_read.py` | Tokens used today match the usage rows even after Redis lost the budget counter |

### Admin login and metrics

- Ten wrong keys from one address give 429 `admin_login_limited` with `Retry-After`. Fifteen sent at once give exactly ten 401s and five 429s.
- A limited address gets 429 even with the right key and is let in again once an attempt refills. A long run of right keys never trips the limit.
- With Redis refused or timing out the count moves to an in-process bucket.
- `X-Forwarded-For` is ignored unless trusted, and then only its last entry counts.
- An empty or short `ADMIN_KEY` gives 503 and a startup warning. The key in a query string is refused. `/admin/session` checks the key.
- Admin answers are `no-store` with no CORS headers, the dashboard cannot be framed, and `/docs` is off by default.
- Key and provider changes are logged without secrets, and provider disable answers while Postgres is down.
- `/metrics` takes `bearer` in any case and refuses a bare token.

### Limits and Redis

- Key requests per minute and the daily budget give 429 with a `Retry-After` (`rate_limit_exceeded`, `budget_exceeded`). The per-user limit gives `user_rate_limit_exceeded`. The token bucket gives `rate_limit_exceeded` with the token message once reservations use it up.
- A refused request takes nothing from the other buckets.
- An estimate above the tpm limit or the daily budget is a 400, and `tools` count towards the estimate.
- Redis refused: the key's rpm (capped at `FALLBACK_RPM`), the per-user limit and the tpm are kept in memory.
- A Redis that accepts and never answers gives 503 `limiter_unavailable`, and the next request is refused at once instead of waiting again.
- Redis paused for 2.5 s with `CLIENT PAUSE` during a burst: no more than the limit passes.
- The decision between refused and timed out is checked against real sockets: a refused port, an unknown host, a server that never answers, one that closes after the command.

### Usage rows

- Each way a request ends (answer, provider 400, provider 500, client leaves, 429) frees its slot, and ten hang-ups against a queue of 3 still leave room. A request cancelled before the response started is cleaned up by the middleware.
- The exact match with the mock's count is for finished requests, plain and streaming. A stream the client cuts off has no provider usage, so its tokens are estimated from the relayed text and the test checks they are between 1 and what could have been sent.
- A non-streaming call whose client leaves is cancelled at the provider and keeps its full reservation, so repeated hang-ups reach a 429.

### Failover

- **Moves on and counts for the breaker:** a 500, a stream that ends before any content, a refused connection (killed provider test), a 200 carrying a `server_error` (body or first event). Five answers of the last kind open the breaker.
- **Moves on without counting:** a 401, a 429, a provider 400. The caller gets the 400 as `upstream_rejected` only when nothing else answers.
- **A 200 carrying a request-caused error** moves on without counting too. When nothing else answers it goes back as `upstream_rejected`, and six in a row leave the breaker closed for other keys.
- **A slow provider** gives 504 when nothing else is left, also one that keeps sending single bytes (`test_proxy.py`).
- **A failure mid-stream** ends with an error event.

### Bad input

- The body size cap holds by `Content-Length` and for chunked uploads.
- Bad `max_tokens` and `n`, an unknown alias and a body that JSON cannot carry (`test_bad_json_values.py`) are refused.
- Bad request ids are replaced, and broken config files are refused at startup.

### Providers

- **Hugging Face:** the bearer token, the router model ids for `main` and `small`, `response_format` passed through, streaming with usage in the last chunk. 401 and 402 mark `hf` down, 404 and 429 fail over without touching the breaker, 503s open it.
- **Sasta:** requests go to the stand-in when it is healthy and get 503 `no_provider_available` when it is not. The shared secret header is sent.
- **No health URL:** such a provider counts as up after its first real answer.

### The public example

- **Only the example key.** Keys, ids, event details and real traffic never appear, also when another key uses the same request ids.
- **The last run stays.** A run from last week is still there. After 30 minutes every other row of the key is gone, and only a newer finished run replaces it. A run that is cut off, or that cannot be saved, leaves the one before it on the page.
- **One run at a time.** Two visitors who start at the same moment get the same run. Joining one does not use up a visitor's own run.
- **Single requests.** What the page shows is what a caller would get, and the limits per address and for all visitors hold.

### What it costs and when it runs

The tests use local stand-ins for Hugging Face and Sasta Ollama, so they cost nothing.

The unit tests of the UI are next to it, in `admin-ui/src/test/`, one file per page or helper: login and logout, making and disabling a key, polling, paging and filters, the state words of a provider, the live indicator, the public page during a run, and what the page shows when the API or the database is down.

CI runs all of it on every push, except the 50-run concurrency check, which I run by hand. The last full pass had 100 of 100 green (`loadtest/results/concurrency-20261214-175829.txt`).

## Deployment tests

`tests/deploy/run.sh` runs the real `scripts/deploy.sh` and `ops/vm-deploy` without a VM, and CI runs it in the `checks` job. Git is real: the test makes a throwaway repo with four commits and an origin, and a clone of it plays the VM. `flock`, the state file and `deploys.log` are real too. `docker` is fake: `tests/deploy/fake-bin/docker` is a shell script that keeps "which image runs" and "which Caddyfile Caddy has" in files and can be told that an image never becomes healthy. `sleep` is fake so the health loops do not wait.

| Case | What must happen |
|---|---|
| Requests the deploy key must not be able to make | `vm-deploy` exits 2 or 3 and docker is never called |
| First deploy, then the next commit | exit 0, the state file has `current` and `previous`, `deploys.log` says `ok` |
| A commit older than the running one | exit 3, nothing started, state unchanged, `deploys.log` says `refused` |
| An image whose baked-in `GIT_SHA` is another commit, an image that cannot be pulled, third-party images that cannot be pulled, `.env` readable by others | exit 3, nothing started |
| A new image that never becomes healthy | exit 1, the previous image runs again, the tree is back on its commit, `deploys.log` says `rolled-back` |
| The same, and the previous image is unhealthy too | exit 2, `rollback-failed` |
| A commit that changes the `Caddyfile`, and one that does not | Caddy is recreated only in the first case, before the gateway, and again on the way back |
| Monitoring on, with and without Diablo on the machine | Diablo's Compose file is used only when Diablo is there, and the containers that read their config only at the start are restarted |
| `rollback` | the `previous` image runs, and `current` and `previous` swap |
| Another deploy holds the host lock | it waits and then deploys; with a 1 s limit it exits 3 and starts nothing |

The requests in the first row are a `;`, a short sha, an image from another registry, a `sha-` tag of another commit, `status` with an argument, an unknown command, `rollback` without a state file and a sha that is not on `origin/main`.

To see that the cases can fail, I broke `deploy.sh` in five ways in a copy (never recreate Caddy, accept older commits, skip the `GIT_SHA` check, skip the rollback, ignore the lock), and each time the matching cases failed.

`tests/deploy/caddy.sh` starts the gateway behind the real `Caddyfile` on my laptop. It stops the gateway for 3 seconds and checks that a request sent in that time waits and gets its answer, and that a question ran exactly once. It also checks that the page files are compressed and may be kept, and that an event stream is not compressed. CI does not run it, so I run it after a change to the `Caddyfile`.

`tests/deploy/pull-backups.sh` tests the backup copy script, with a fake `ssh` that runs on the same machine. What I ran on the real server, including a release that cannot start, is in [DEPLOYMENT.md](DEPLOYMENT.md#what-i-ran).

## Monitoring tests

`promtool test rules` feeds made-up series to the alert rules in CI, and `tests/monitoring/run.sh` starts the real monitoring stack on my laptop and checks the public dashboard through Caddy ([OBSERVABILITY.md](OBSERVABILITY.md#how-it-is-checked)).
