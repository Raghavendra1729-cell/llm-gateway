# Testing

How I check that the gateway does what `REQUIREMENTS.md` says. Load, failure and shutdown numbers are in `load-test.md`.

## Running the tests

    docker compose up -d postgres redis
    source .venv/bin/activate
    pytest -q                                  # unit + integration, skips the 50-run check
    pytest -q tests/unit                       # no Docker needed
    LIMIT_TEST_RUNS=50 pytest -q -m concurrency
    pytest -q tests/integration/test_provider_killed.py -rP   # prints kill timings

The integration tests start the gateway and the mock providers as real HTTP servers inside the test process. They use their own database (`gateway_test`) and Redis database 15, so they do not touch the Compose data. To use other stores, set `TEST_PG_SERVER` (user:password@host:port), `TEST_DB` and `TEST_REDIS_URL` (see `tests/conftest.py`). Run one pytest session at a time: two sessions share that database and get in each other's way.

Dashboard:

    cd admin-ui && npm ci
    npm run lint && npm run typecheck && npx vitest run && npm run build

## What each part proves

| Requirement | Test | How |
|---|---|---|
| Streaming passes through unchanged | `test_chat.py`, `test_tokens_sse.py` | Streams from the mock end with `[DONE]`; the official `openai` Python client works against the gateway, both plain and streaming |
| Keys stored hashed, revoke works at once | `test_admin_keys.py`, `test_keys.py` | The full key comes back once at creation and is never listed again; lookups go by its sha256; a revoked key is refused on the next request, including the race where a lookup is in flight during the revoke |
| Admin login | `test_admin_auth.py`, `test_admin_attempts.py`, `test_health.py` | Ten wrong keys from one address give 429 `admin_login_limited` with `Retry-After`; fifteen sent at once give exactly ten 401s and five 429s; a limited address gets 429 even with the right key and is let in again once an attempt refills; a long run of right keys never trips the limit; `/admin/session` checks the key; key and provider changes are logged without secrets; provider disable answers while Postgres is down; `/docs` is off by default; `/metrics` takes `bearer` in any case and refuses a bare token; a provider with no health URL shows up after a real answer; `X-Forwarded-For` is ignored unless trusted, and then only its last entry counts; an empty or short `ADMIN_KEY` gives 503 and a startup warning; the key in a query string is refused; admin answers are `no-store` with no CORS headers; the dashboard cannot be framed; with Redis refused or timing out the count moves to an in-process bucket |
| The rate limit is exact under concurrency | `test_concurrency.py` | 200 parallel requests against a key limit of 20 and a per-user limit of 5. Exactly the limit passes, plus at most what refilled during the burst |
| 429s name the limit | `test_limits.py` | Key requests per minute and the daily budget give 429 with a `Retry-After` (`rate_limit_exceeded`, `budget_exceeded`); the per-user limit gives `user_rate_limit_exceeded`; a refused request takes nothing from the other buckets; the token bucket gives `rate_limit_exceeded` with the token message once reservations use it up; an estimate above the tpm limit or the daily budget is a 400, and `tools` count towards the estimate |
| Redis down or slow | `test_limits.py`, `test_redis_guard.py`, `test_tokens_sse.py` | Refused Redis: the key's rpm (capped at `FALLBACK_RPM`), the per-user limit and the tpm are kept in memory. A Redis that accepts and never answers gives 503 `limiter_unavailable`, and the next request is refused at once instead of waiting again. Redis paused for 2.5 s with `CLIENT PAUSE` during a burst: no more than the limit passes. The refused or timed out decision is checked against real sockets (refused port, unknown host, a server that never answers, one that closes after the command) |
| Daily budget | `test_limits.py`, `test_tokens_sse.py` | Rebuilt from Postgres after Redis loses its data; at UTC midnight the next request uses a new budget key and the rebuild asks Postgres for that same day |
| Usage rows are not lost on shutdown | `test_usage_writer.py` | `stop()` returns only after every queued row was written; transient errors are retried and a bad row is dropped alone |
| Every answered request has a usage row | `test_usage_slots.py`, `test_limits.py` | With Postgres locked and 10 requests in flight against a queue of 3, the extra requests get 503 `usage_backlog_full` and every 200 has its row |
| Queue slots are given back | `test_usage_slots.py`, `test_stream_abandon.py` | Each way a request ends (answer, provider 400, provider 500, client leaves, 429) frees its slot; ten hang-ups against a queue of 3 still leave room. A request cancelled before the response started is cleaned up by the middleware |
| Streams are charged for what was sent | `test_stream_abandon.py`, `test_usage.py` | A stream whose first send fails still writes its row; a client leaving mid-stream is charged for the text streamed, not the whole reservation |
| Postgres down | `test_keys.py`, `test_admin_keys.py` | A key that is not cached gets 503 `auth_unavailable`; a revoke, re-enable or limit change that cannot reach Redis answers 503 `cache_unavailable` (the revoke is still saved in Postgres); limits above the int4 column are a 400 |
| Usage totals match what was sent | `test_usage.py` | For finished requests, plain and streaming, the token sums in Postgres equal exactly what the mock says it sent. A stream the client cuts off has no provider usage, so its tokens are estimated from the relayed text and the test checks they are between 1 and what could have been sent |
| Failover before the first byte only | `test_failover.py`, `test_routing.py`, `test_provider_killed.py` | A 500, a 401, a stream that ends before any content and a 200 carrying a `server_error` (body or first event) move to the next provider, and five of those open the breaker; a 200 carrying a request-caused error goes back as `upstream_rejected`, and six in a row leave the breaker closed for other keys; a refused connection does too (killed provider test); a slow provider gives 504 when nothing else is left; a failure mid-stream ends with an error event; a provider 400 moves to the next provider without counting against the breaker, and the caller gets it as `upstream_rejected` only when nothing else answers; a 429 does not open the breaker |
| Killing a provider causes no client errors | `test_provider_killed.py` | A real mock subprocess is SIGKILLed while 8 workers send requests; every non-streaming request still succeeds |
| X-Request-Id reaches the provider | `test_chat.py` | The mock records the id it received |
| Client disconnect closes the upstream call | `test_cancel.py`, `test_stream_abandon.py` | The mock sees the cancel; the usage row says `client_cancelled`; a non-streaming call is cancelled within 1.5 s and keeps its full reservation, so repeated hang-ups reach a 429 |
| Bad input is refused early | `test_body_limit.py`, `test_system.py`, `test_limits.py`, `test_chat.py`, `test_config.py` | Body size cap by Content-Length and for chunked uploads; bad `max_tokens` and `n`; unknown alias; bad request ids replaced; broken config files refused at startup |
| Refused requests are counted | `test_refusals.py` (unit and integration) | Each of the five refusal statuses is counted per key and minute and listed by the admin API; other codes are ignored; a failed flush keeps the counts for the next one; a flush cancelled mid-write keeps them |
| Graceful shutdown | `test_shutdown.py` | Stopping the gateway cancels an open stream, writes its `client_cancelled` row and flushes the usage queue |
| Upstream limits and timings | `test_upstream.py` | With no `max_tokens` from the client the provider gets the default cap; a client's own limit is passed unchanged; `ttft_ms` is the first content chunk, not the role chunk |
| Capability routing | `test_router.py`, `test_failover.py` | A provider without a used capability is skipped; if none has it the caller gets 400 naming it |
| Key cache cannot be planted | `test_admin_keys.py`, `test_keys.py` | Cached records are stored under an HMAC name, and a stale fill after a revoke is still refused |
| Provider credentials stay rejected | `test_health.py` | After 401, 402 or 403 a good health ping does not bring the provider back; enabling it again does |
| Breaker states | `test_breaker.py` | Opens, half-opens and closes on a fake clock; outcomes from before a state change are ignored |
| Hugging Face path | `test_hf_path.py`, `test_proxy.py` | The real `providers.yaml` with `HF_URL` pointed at a local stand-in: the bearer token, the router model ids for `main` and `small`, `response_format` passed through, streaming with usage in the last chunk, 401 and 402 mark hf down, 404 and 429 fail over without touching the breaker, 503s open it |
| Connected mode | `test_connected_mode.py` | `small`, and `main` while HF has no token, go to a stand-in Sasta when it is healthy and get 503 `no_provider_available` when it is not; the shared secret header is sent |
| Dashboard shell and deep links | `test_dashboard.py` | Deep links return the built `index.html`, static assets pass through, and a missing build returns 404 |
| Public example endpoints and demo runner | `test_public.py` | `/public/*` reads demo-key data only, hides keys/ids/event details and real traffic, caches answers, caps paging at 500 rows, runs/replaces/expires demo traffic, and redirects `/` to `/dashboard/` |
| Public stats database errors | `test_public_errors.py` | A database error on `/public/requests` returns 503 `stats_unavailable` |
| Loopback-only simulated provider | `test_sim.py` | `/sim` answers loopback callers only and returns 404 to external callers or forged `X-Forwarded-For` headers |
| Public stats TTL cache | `test_ttl_cache.py` | TTL expiry, per-call TTL override, single-flight coalescing on parallel misses, failed loads not cached, and `max_entries` eviction |
| Prometheus alert rules | `monitoring/rules/tests/infrastructure_test.yml` | `promtool test rules` feeds made-up series to check `HostDiskFilling`, `HostDiskAlmostFull`, `SiteDown`, `ContainerRestarting`, and `BackupStale` |
| Dashboard: confirm action | `admin-ui/src/test/ConfirmAction.test.tsx` | Two-click inline confirmation and Escape cancel |
| Dashboard: data table | `admin-ui/src/test/DataTable.test.tsx` | New-row flash only on poll inserts at the top, and scroll container around wide tables |
| Dashboard: empty state | `admin-ui/src/test/EmptyState.test.tsx` | Copy-to-clipboard state and fallback when the clipboard refuses |
| Dashboard: keys page | `admin-ui/src/test/KeysPage.test.tsx` | Key creation, show-once warning, polling, dash for unknown usage, budget bar, inline edit and validation (Enter/Escape), disable confirm, and URL search filter |
| Dashboard: live indicator | `admin-ui/src/test/LiveIndicator.test.tsx` | Transition from Live to Reconnecting keeping data, and ignoring Load more failures |
| Dashboard: login page | `admin-ui/src/test/LoginPage.test.tsx` | `/admin/session` login, memory-only hint, 401 return to login, rate-limit countdown, admin-disabled message, and logout cleanup |
| Dashboard: overview page | `admin-ui/src/test/OverviewPage.test.tsx` | Empty state, daily summary, refusal totals in words, and one alert when the API is unreachable |
| Dashboard: provider lanes UI | `admin-ui/src/test/ProviderLanes.test.tsx` | Per-provider lane states, strip label, hour count, recovered provider, and detail links |
| Dashboard: providers page | `admin-ui/src/test/ProvidersPage.test.tsx` | Down/probing/traffic-up states, event timeline, and enable/disable toggle |
| Dashboard: public page | `admin-ui/src/test/PublicDashboard.test.tsx` | Public endpoints with no admin header, demo run progress and limit errors, one single request with its headers, the empty page, tokens by model, and database-down state |
| Dashboard: query view | `admin-ui/src/test/QueryView.test.tsx` | Keeps data on refetch error, dims data older than 15 s during an error, and shows one alert on cold start |
| Dashboard: refusals section | `admin-ui/src/test/RefusalsSection.test.tsx` | Empty state, refusal rows by reason and key, filter query, and error state |
| Dashboard: requests page | `admin-ui/src/test/RequestsPage.test.tsx` | Cursor paging, statuses in words, failovers, side panel and deep links (including 404), URL filters, and empty-state curl line |
| Dashboard: API client | `admin-ui/src/test/client.test.ts` | Admin key header, OpenAI error parsing, network vs abort errors, and omitting empty query params |
| Dashboard: formatting helpers | `admin-ui/src/test/format.test.ts` | Thousands grouping, ms/s formatting, ID truncation, and local time/timezone formatting |
| Dashboard: lane buckets | `admin-ui/src/test/lanes.test.ts` | 60 one-minute slots, shared scale, Refused/No provider lanes, and clock skew handling |
| Dashboard: provider status words | `admin-ui/src/test/providerStatus.test.ts` | Status precedence, breaker detail text, and singular/plural failure wording |
| Dashboard: status words | `admin-ui/src/test/statusWords.test.ts` | Refusal count summation and missing-field handling |
| Keys page numbers | `test_admin_read.py` | Tokens used today match the usage rows even after Redis lost the budget counter |

No test calls Hugging Face or starts Sasta Ollama. Both are replaced by stand-ins. `test_mock_provider.py` only covers the parts of the mock that the gateway tests rely on.

## What I ran on 2026-12-15

| Check | Result |
|---|---|
| `pytest -q` | passed (the 2 concurrency tests that run 50 times are deselected) |
| `cd admin-ui && npm run lint`, `npm run typecheck`, `npm run build` | clean |
| `npx vitest run` | passed |
| Concurrency, 50 runs of each test | last full pass: 100 passed, saved in `loadtest/results/concurrency-20261214-175829.txt` (run on 2026-12-14, not repeated) |
| Load, failure and shutdown runs | `load-test.md`, with a result file next to every number |
| Image scan | CI now scans the exact image it pushes (see `.github/workflows/ci.yml`); locally I ran `trivy image --severity HIGH,CRITICAL` on the gateway image once on 2026-12-14 and did not keep the output |

Checked by hand on 2026-12-15: a request with `response_format` to `small` skips `sasta` because of its capability flag and gets 503 `no_provider_available` when no other provider can serve it; a plain request to `small` reaches `sasta`; 429s show in `/admin/refusals` while a 401 and the 503s `no_provider_available`, `auth_unavailable` and `budget_unavailable` are not counted (only `limiter_unavailable` and `usage_backlog_full` are, see `BY_CODE` in `app/services/refusals.py`). The shutdown check is in `loadtest/results/shutdown-20261215-055528.txt`.

## Not measured

- Why the gateway returned 503 at 500 requests per second. The current-code run is `loadtest/results/20261215-083308.jsonl` (`load-test.md`); it does not record the 503 code, and I ran each rate once.
- Anything on a server. All runs are on one laptop with the load generator on it.

## Not tested

- No automated test covers `scripts/backup.sh`, `scripts/restore-test.sh` or `scripts/vm-setup.sh`; I ran the first two by hand on the VM. `scripts/deploy.sh` and `ops/vm-deploy` are tested against a fake `docker`, which is not the same as a real one. Both are under "Deployment tests" below.
- The dashboard has unit tests and a build check. There is no automated browser test; the screenshots in the README are from the running dashboard.
- The automated tests use stand-ins for Sasta Ollama and Hugging Face. I sent a few requests to the real Sasta by hand through the gateway (`load-test.md`, shutdown section). No test reaches Hugging Face; the only record of real answers from it is the requests screenshot in the README (2026-12-15, with my own token in `.env`).
- A failed public check that triggers the workflow's own `Roll back` step. In the failure drill the script on the VM rolled back first, so that step was skipped.
- A certificate renewal, and a deploy that changes a migration (the pre-deploy dump).

## Deployment tests

`tests/deploy/run.sh` runs the real `scripts/deploy.sh` and `ops/vm-deploy` without a VM, and CI runs it in the `checks` job. Git is real: the test makes a throwaway repo with three commits and an origin, and a clone of it plays the VM. `flock`, the state file and `deploys.log` are real too. `docker` is fake: `tests/deploy/fake-bin/docker` is a shell script that keeps "which image runs" and "which Caddyfile Caddy has" in files and can be told that an image never becomes healthy. `sleep` is fake so the health loops do not wait.

| Case | What must happen |
|---|---|
| Requests the deploy key must not be able to make (a `;`, a short sha, an image from another registry, a `sha-` tag of another commit, an unknown command, a sha that is not on `origin/main`) | `vm-deploy` exits 2 or 3 and docker is never called |
| First deploy, then the next commit | exit 0, the state file has `current` and `previous`, `deploys.log` says `ok` |
| A commit older than the running one | exit 3, nothing started, state unchanged, `deploys.log` says `refused` |
| An image whose baked-in `GIT_SHA` is another commit, an image that cannot be pulled, third-party images that cannot be pulled, `.env` readable by others | exit 3, nothing started |
| A new image that never becomes healthy | exit 1, the previous image runs again, the tree is back on its commit, `deploys.log` says `rolled-back` |
| The same, and the previous image is unhealthy too | exit 2, `rollback-failed` |
| A commit that changes the `Caddyfile`, and one that does not | Caddy is recreated only in the first case, and again on the way back |
| `rollback` | the `previous` image runs, and `current` and `previous` swap |
| Another deploy holds the host lock | it waits and then deploys; with a 1 s limit it exits 3 and starts nothing |

To see that the cases can fail, I broke `deploy.sh` in five ways in a copy (never recreate Caddy, accept older commits, skip the `GIT_SHA` check, skip the rollback, ignore the lock), and each time the matching cases failed.

What this does not show: that a real Docker does what it is told (a container that crashes on start, a pull that hangs, Compose recreating the right services), the monitoring half of `deploy.sh` (token files, `sudo chown`, the Prometheus restart, it is off in the test), the pre-deploy dump when a migration changes, the image tidy-up, and an ssh connection that drops halfway. The real runs on the VM below cover some of that.

CI also runs shellcheck on `scripts/*.sh` and `ops/vm-deploy`, `docker compose config -q` on the four Compose files, `promtool check config` (with both local and VM targets), `promtool test rules`, `amtool check-config`, and `caddy validate` on the `Caddyfile`. `tests/unit/test_metrics.py` covers `gateway_build_info`, and `tests/integration/test_routing.py` checks that `/v1/status` has the keys `version` and `providers`. What else I did, and what it showed:

- **Real runs on the VM, 2026-12-16.** The first pull-by-digest deploy of the gateway took 24 s (about 6 s of that were failed health checks while Caddy, Postgres and Redis were recreated because their image tags were pinned that day). Later forward deploys took 6 to 20 s. A commit older than the running one was refused with exit 3, for both apps. A Diablo deploy printed "waiting for the deploy lock" and continued.
- **A bug only the real run found.** An earlier fake-`docker` harness of mine had passed, but on the VM the dispatcher checked out the old commit before a rollback, so that commit's older `deploy.sh` ran and did not know `--image`. Rollback and refused older commits now run the `deploy.sh` that is on the host.
- **Review findings, fixed:** `RepoDigests[0]` on a runner can be the local name instead of the ghcr one; a rollback to an old image failed the version check (it is now only checked for new images); an ssh disconnect could kill a deploy halfway (HUP is ignored and output goes through `tee`); the local `sha-` tag was applied before the `GIT_SHA` check.
- **Rollback drill with old images.** On the VM I rolled both apps back to the images I had built on the VM before (`gateway-local:<sha>`, `diablo-app:<sha>`). The site stayed healthy, and going forward again worked. `/srv/deploy/deploys.log` has the lines.
- **Failure drill through the real pipeline.** I pushed a commit that passes CI but cannot start in production (the prod providers file pointed at a file that does not exist). CI went green and the deploy job ran. `deploy.sh` saw "gateway container is restarting", rolled back to the previous image and logged `rolled-back` after 21 s; the deploy job ended red and the public site was back on the old version. Then I reverted the commit with a normal push: CI green, the deploy job succeeded by itself, `deploys.log` shows `ok` in 14 s, and `/v1/status` showed the new version. About 4 minutes from `git push` to live.
- **The deploy workflow.** A manual `workflow_dispatch` deploy ran green end to end (settings check, ssh, verify; the rollback steps were skipped), and the push-to-deploy run above went through the same workflow.
- **The deploy key.** From my Mac with the gateway key's forced command: `status` worked; `id` and `ls /; id` were refused; an ssh port forward was refused ("administratively prohibited"); asking the Diablo key to deploy the gateway image was refused; wrong input exited 2.
- **Restore drill.** `scripts/restore-test.sh` on the VM restored the newest dump into a throwaway Postgres and the counts fit: `api_keys` 1, `usage_records` 13. I did not restore into the live database.
- **No record of a run for:** a failed public check that triggers the workflow's `Roll back` step, a certificate renewal, a deploy that changes a migration, a scheduled run of `uptime.yml`, and a rebuild of the VM from nothing.
