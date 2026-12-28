# Decisions

Each entry says what I chose, the main alternative I rejected, and why.

## D1. Token buckets in one Lua script

- **Choice:** A token bucket per key for requests and one for tokens, plus the daily budget, all checked and deducted by one Lua script on Redis `TIME`.
- **Rejected:** Fixed window (twice the limit across an edge), sliding window log (memory grows with traffic), three separate checks (a request failing the third is already charged for the first two).
- **Why:** Constant time, bursts allowed, a request can cost more than 1, and all-or-nothing is atomic.
- **Note:** The capacity equals the per-minute limit, so a full bucket plus a minute of refill lets up to about twice the limit through in the first minute.

## D2. Reserve tokens, then settle

- **Choice:** Before the call I take an estimate: characters of the whole body divided by 4, plus `max_tokens`. After the call I correct by the real usage. If the client sends neither `max_tokens` nor `max_completion_tokens`, I send `max_tokens = DEFAULT_MAX_TOKENS` upstream, the same amount I reserved.
- **Rejected:** Charging after the answer (100 parallel requests all start before any is charged). Refusing streaming.
- **Why:** The real count is known late. Sending the default upstream means the provider cannot produce more than I reserved.
- **Note:** A low estimate can push the bucket below zero; the key then waits longer.

## D3. Redis down or slow: fall back only when it refused

- **Choice:** If the connection was refused or the host did not resolve, no command reached Redis, so I use in-process buckets: at most `FALLBACK_RPM` (10) requests a minute for a key and for a user, and the key's own tokens per minute. Anything else (timeout, dropped connection, no free pool connection) returns 503 `limiter_unavailable`. After a failure Redis is skipped for `REDIS_RETRY_S` (5 s). The paths are drawn in [ARCHITECTURE.md](ARCHITECTURE.md#when-redis-refuses-or-hangs).
- **Rejected:** Falling back on every error (a paused Redis later ran queued scripts and more than the limit passed). Blocking everything (Diablo would go down because of a cache server).
- **Why:** A refused connection means nothing happened. A timeout means Redis may still run my script, so I refuse for a few seconds rather than break the limit.
- **Note:** The daily budget is not checked in the fallback, and fallback buckets are per process. `localhost` can resolve to two addresses and report one combined error, so the default `REDIS_URL` uses `127.0.0.1`.

## D4. Daily budget rebuilt lazily from Postgres

- **Choice:** If the budget key is missing in Redis, the limiter seeds it from today's tokens in `usage_records` with `SET NX` and checks again. The budget day is the UTC date from the app clock, not Redis `TIME`.
- **Rejected:** A startup rebuild job (Redis can lose data later).
- **Why:** It handles every way a key can go missing, and `NX` stops two seeds overwriting each other. The key and the Postgres sum use the same date, so a rebuild after midnight reads the new day.

## D5. Per-user limit inside a key

- **Choice:** A key can have `user_rpm_limit`. A request with the OpenAI `user` field is also checked against a per-user bucket in the same script. It counts requests, not tokens. Code `user_rate_limit_exceeded`.
- **Rejected:** Limiting inside Diablo (limits would live in two places) or by client IP (the gateway only sees Diablo's IP).
- **Why:** Without it one noisy visitor uses the whole key bucket.
- **Note:** The key holder sends the user id. The key's own limit and daily budget still sit above it.

## D6. Key cache in Redis with HMAC names and a revoke tombstone

- **Choice:** A key record is cached 60 s under `key:` + HMAC-SHA256(`KEY_CACHE_SECRET`, sha256 of the key). With an empty secret it is random per process. Revoke writes a `revoked` marker and fills use `SET NX`, so a racing fill cannot bring back the active record.
- **Rejected:** Plain sha256 names (someone who writes to Redis could plant a record for a token they choose). Signing the values (more code than the smallest sound fix). Dropping the cache: every request would then depend on Postgres, which defeats the usage buffer for short Postgres outages.
- **Why:** With HMAC names a planted record is never found for a chosen token. Revoking a leaked key has to work at once.
- **Note:** Set `KEY_CACHE_SECRET` when several processes share Redis. If Redis is down when a key is changed, the admin call answers 503 `cache_unavailable`, for a revoke, a re-enable and a limit change alike. A lookup that races with a limit change can keep the old limits for up to 60 s.

## D7. Health checks and a count-based breaker

- **Choice:** Ping each health URL every 5 s: two failures mark it down, one success marks it up. Separately the breaker opens after 5 real failures in 30 s, for 20 s, then lets one trial through. Each breaker has a generation number so an old request cannot close or reopen it.
- **Rejected:** Only pings (a provider can answer `/health` and fail real calls). Only a breaker (the first requests after the Mac sleeps pay for it).
- **Why:** The ping finds "Mac is off" early, the breaker finds what the ping misses.
- **Note:** State is per process and starts as unknown, which routing treats as up.

## D8. What counts against the breaker

- **Choice:** Only provider faults: connection errors, timeouts, 5xx, empty or broken answers, a 200 with a provider-side `error`, a stream cut mid-way. A 429 means busy: fail over, no count. A 404 fails over without counting and logs an error. Any other 4xx (and a 200 whose error the request caused) fails over without counting; if nothing else answers, the caller gets `upstream_rejected` with that status. The caller gets the error of the last failure.
- **Rejected:** Counting every non-2xx (one caller sending bad bodies could take the provider from everyone).
- **Why:** The breaker is shared by all keys. For the same reason a body that cannot be sent on as JSON is a 400 before a provider is chosen ([incidents.md](incidents.md#a-bad-number-in-one-request-opened-the-breaker-for-everyone)).

## D9. Credential errors keep a provider down

- **Choice:** A 401, 402 or 403 marks the provider down, fails over and logs an error. It works even without a health URL. It stays down until I enable it in the admin API or restart; pings do not bring it back.
- **Rejected:** Letting a good ping clear it. Pings carry no credential, so they cannot tell whether the key was fixed, and the provider would flap down and up every few seconds.
- **Why:** It is my misconfiguration or an empty account. Retrying changes nothing.

## D10. Provider capabilities and request-based skipping

- **Choice:** `providers.yaml` can set `supports: [response_format, tools]` per provider (default both; sasta has none). A request uses tools when `tools` or `functions` is non-empty, and response_format when it is not `{"type": "text"}`. Routing skips providers that lack a used capability. If no provider in the alias has it: 400 `invalid_request` naming it. If some do but none of them is usable right now (for example `hf` has no token), the caller gets 503 `no_provider_available`.
- **Rejected:** Stripping the fields before sending (the caller asked for JSON or tool calls and would silently get plain text). Sending them anyway works too, since a provider 4xx fails over ([D8](#d8-what-counts-against-the-breaker)), but it costs a wasted call every time.
- **Why:** The failure is known in advance.

## D11. No retry after the stream started

- **Choice:** Send an error event and `[DONE]`, record partial usage.
- **Rejected:** Continue on another provider (mixed text from a different model).
- **Why:** Failover is only safe while the client has seen nothing.
- An error event the provider sends in the middle of a stream ends it the same way, and the row says `stream_error`. The breaker counts it only when the provider was at fault.

## D11b. A connection pool per provider

- **Choice:** Every provider address has its own 500 connections. A request that gets none within 1 second goes to the next provider, and gets 503 with `Retry-After` when there is none. A full pool is our own limit, so it never counts against the breaker or the health check.
- **Rejected:** One shared pool, which is what I had. A provider that hangs takes every connection, and the healthy one behind it times out while waiting for its own ([incidents.md](incidents.md)).
- **Note:** `USAGE_BUFFER_MAX` (1000) bounds all requests in flight together, and the key's requests and tokens per minute bound one key.

## D12. A client that leaves is cancelled upstream, but still pays

- **Choice:** On disconnect I cancel the provider call. If the provider had the request and nothing reached the client, the whole reservation is kept. A stream that relayed text is charged what was streamed, at least the prompt estimate. Only a request that never reached a provider is refunded, including its request and per-user allowance. Row status `client_cancelled`.
- **Rejected:** Refunding everything (hang up and never use limits).
- **Why:** The provider may already be spending tokens.
- **Note:** Requests admitted by the in-process fallback are not refunded.

## D13. One usage row per request

- **Choice:** A gateway id (`gw_` plus uuid) is unique in `usage_records`; the row is written once, after the response, with a duplicate-ignoring insert. The client's `X-Request-Id` goes in a separate column. Stream usage comes from the provider (`include_usage`); my estimate is the fallback, marked `tokens_estimated`. A stream ends `ok` only after `[DONE]`; other errors are `stream_error`. `ttft_ms` is time to the first chunk with output.
- **Rejected:** The client's id as unique key (honest repeats lose a row).
- **Why:** Failover belongs to one request and one row.

## D14. Usage queue as back-pressure

- **Choice:** Admission reserves a slot in a bounded in-process queue (`USAGE_BUFFER_MAX`). If rows plus held slots reach it, the request gets 503 `usage_backlog_full`. At the end the row fills its slot with `put_nowait`, which cannot fail. A background task writes batches and retries.
- **Rejected:** Writing in the request (fails when Postgres is down). Checking only "is the queue full" at admission (688 rows lost in one overload run, `incidents.md`). `await queue.put()` at the end (unsafe during cancellation).
- **Why:** I chose accounting over availability: when Postgres is down long enough, new requests get 503 rather than run unrecorded.
- **Note:** The cap also bounds the requests in flight per process.

## D15. Refused requests are counters, not rows

- **Choice:** Per-minute counts in `refused_requests (minute, key_id, status, count)`, kept in process and flushed every `REFUSALS_FLUSH_S` (5 s) in one upsert; retried if the write fails; flushed on shutdown. Statuses: `rate_limited`, `user_rate_limited`, `budget_exceeded`, `limiter_unavailable`, `usage_backlog_full`. Shown in `/admin/usage/summary` and `GET /admin/refusals`.
- **Rejected:** One row per refusal (a key holder could write rows as fast as they send requests).
- **Why:** At most one row per key, reason and minute.

## D16. Graceful shutdown

- **Choice:** uvicorn `--timeout-graceful-shutdown 10`, Compose `stop_grace_period: 30s`. Open streams are cancelled after 10 s, the gateway waits up to 2 s for them to end and queue their rows, and then writes the usage queue and the refusal counters. `tests/integration/test_shutdown.py` covers it.
- **Rejected:** uvicorn's default, which waits for every stream to end. Docker kills the container after its own 10 s, so a long stream was killed before its row was written.
- **Why:** A normal restart should lose no accounting.

## D17. One cleanup path

- **Choice:** `Call.close` finishes a call (row queued, limits settled) or releases it, however the request ended. The route registers it with the middleware's per-request cleanup, which runs in a `finally`. Only a complete non-streaming answer calls `Call.finish` earlier, so its header can show the settled limits; `finish` runs once, so `close` then changes nothing.
- **Rejected:** Cleanup in the streaming response or a background task (a request cancelled before the response starts kept its slot).
- **Why:** One place to reason about. `gateway_usage_slots_held` in `/metrics` shows a leak.

## D18. Aliases: main, small, mock

- **Choice:** Clients ask for an alias; `providers.yaml` maps it. `main` = hf then sasta, `small` = sasta then hf, `mock` = mock then mock-b (tests and demos). A provider whose key variable is empty is skipped. With no usable real provider the caller gets 503 `no_provider_available`.
- **Rejected:** The mock inside `main`/`small` (a demo could look real).
- **Why:** I can change providers without touching Diablo.
- **Note:** Diablo sends `main` for its chat turns and `small` for one short email-cleanup call, so with `HF_TOKEN` set every chat turn goes to Hugging Face first and spends credit.

## D19. I removed the response cache

- **Choice:** No cache (header, `CACHE_TTL_S`, metric, `cache_hit` column gone).
- **Rejected:** Keeping it, or a semantic or stream cache.
- **Why:** Diablo streams at temperature above 0, so it never hit. It also stored answer text in Redis, against D20.

## D20. What is logged and stored

- **Choice:** Sizes, ids, timings, status, key prefix. No prompt or answer text, ever.
- **Why:** Diablo visitors type free text; I do not want it in a second system.

## D21. Public endpoints

- **Choice:** `/v1/status` is open and shows the running version and, per provider, only name, usable, state and last seen. `/metrics` needs `Authorization: Bearer <METRICS_TOKEN>` (scheme in any case) when it is set and is open when it is empty, with a warning at startup.
- **Rejected:** Full admin view on public status. Closing `/metrics` when the token is empty: on a laptop Prometheus and the tests scrape it without one, and closing it would need a second setting to open it again.
- **Why:** Public endpoints show nothing per key. Metrics have no key or user labels either.
- **Note:** Set `METRICS_TOKEN` on a public host. As a second layer, the `Caddyfile` answers 404 for `/metrics`.

## D22. Stack

- **Choice:** Python 3.13 and FastAPI, asyncpg with hand-written SQL and numbered migrations, one VM with Compose, a real mock provider with runtime controls, k6 for load.
- **Rejected:** Go (learning cost), an ORM and Alembic (five tables), Kubernetes, patching HTTP in tests, a Python load tool (it could be the bottleneck).
- **Why:** Smallest real thing. Postgres, Redis and both mocks publish on 127.0.0.1 only.
- **Note:** It is a single process, so the breaker, health, fallback buckets, refusal counters and the usage queue are per process.

## D23. Dashboard: provider lanes instead of a chart

- **Choice:** One row per provider: state, breaker, 60 small SVG bars for the last 60 minutes on one scale. State words come from `lib/providerStatus.ts`.
- **Rejected:** Recharts stacked area (default look, biggest dependency).
- **Why:** A failover shows as bars stopping in `mock` and starting in `mock-b`.

## D24. Dashboard: one live indicator

- **Choice:** A top-bar dot reads the TanStack Query cache: "Live, updated 3 s ago" or "Reconnecting". A red banner only shows when a page has no data yet. When the gateway stops answering, the keys, refusals and providers pages say after 15 s from when their numbers are.
- **Rejected:** A banner per failed section (two on the overview, both read by screen readers).
- **Why:** One place answers "is this live", and old numbers stay on screen.

## D25. Rate limits and budgets live in the gateway, not in the callers

- **Choice:** Limits (requests and tokens per minute, per-user, daily budget) belong to the gateway key and are checked there, before any provider is called.
- **Rejected:** A limiter inside Diablo and one inside Sasta Ollama, each with its own counters.
- **Why:** Both projects call models, and the provider's cost and capacity are shared, so one budget per key has to be counted in one place. A limit inside each app cannot see what the other spent, cannot stop a leaked key (the gateway can revoke it at once), and would need the same code twice. A bug in one app cannot switch the limit off, because the app does not enforce it.
- **Note:** The apps handle a 429 and read `Retry-After`. D3 says what happens when Redis is down.

## D26. One admin key, with failed logins limited per address

- **Choice:** The dashboard and admin API use one `ADMIN_KEY` sent in the `X-Admin-Key` header, never in a URL.
  - *Comparing.* It is compared as sha256 digests with `hmac.compare_digest`, so neither the content nor the length leaks through timing. A key shorter than 32 characters (or none) turns the admin API off: every `/admin` call gets 503 `admin_disabled` and startup logs a warning.
  - *Limiting.* Every admin call first reserves one attempt from a per-address token bucket of 10 that refills one per minute, in one Redis script call that checks and takes together. If none is left the call gets 429 `admin_login_limited` with `Retry-After` and the key is not looked at. A right key gives the attempt back, so the dashboard's polling never uses the budget; a wrong or missing one keeps it and gets 401.
  - *Shared code.* The bucket is the limiter's own code: the same Lua helpers as the key buckets (`bucket.lua`), the same Redis guard, and the same in-process `BucketMap` when Redis fails.
  - *Client address.* It is the socket peer unless `TRUST_X_FORWARDED_FOR=true`; then it is the last entry of `X-Forwarded-For`, the one my proxy adds. uvicorn runs with `--no-proxy-headers` so this setting is the only place that decides.
  - *Dashboard.* It logs in with `GET /admin/session`, which does not touch Postgres, keeps the key in React state only, drops it on logout and on any 401, and stops its polling when it does. Key and provider changes are logged as `admin action` with the client address (never the key).
  - *Browser.* Admin answers carry `Cache-Control: no-store`. The dashboard is sent with `X-Frame-Options: DENY` and a CSP with `frame-ancestors 'none'` and scripts from the same origin only. There is no CORS, so another site cannot call the admin API from a browser. FastAPI's `/docs`, `/redoc` and `/openapi.json` are off unless `API_DOCS=true`.
- **Rejected:**
  - User accounts, passwords, OAuth or a sessions table (one person uses this).
  - A cookie from a `POST /admin/login`: it would keep the key out of page memory, but brings CSRF and a session store to think about; a header cannot be sent by another site, and the CSP keeps foreign scripts off the page.
  - `localStorage` (any script on the origin can read it and it outlives the tab).
  - Checking and charging in two calls (parallel wrong keys all passed the check before any was charged).
  - Letting the right key in while the address is limited: then every guess is still tested and the right one still works, so the limit stops nothing.
  - Counting every call (the dashboard polls every 5 s).
  - Failing closed when Redis is down.
- **Why:** The real protection is the key: 32 random characters from `secrets.token_urlsafe` is about 190 bits, which no number of HTTP requests gets through. The limit is a second layer for a weaker key and turns floods of guesses into cheap 429s. When Redis is down or slow I fall back to the in-process bucket for every kind of failure, unlike D3: a few extra attempts during a Redis problem cost nothing, while refusing everyone would lock me out when I need the dashboard most.
- **Note:** Behind a proxy `TRUST_X_FORWARDED_FOR` must be on, or all visitors share the proxy's bucket. With no proxy in front it must stay off, or a caller can pick a new address for every guess. People behind one address share its bucket, so wrong keys from there lock the dashboard until an attempt comes back, about a minute after the last wrong one. The overview sends four calls at once and each needs a free attempt, so right after 7 to 9 wrong keys some of them can get a 429.

## D27. Dashboard: confirm what stops traffic, keep filters in the URL

- **Choice:** Disabling a key or a provider asks once, inline, and says what will happen; enabling does not ask. Request filters, the refusal reason and the key search live in the query string, so a reload or a shared link keeps them; the admin key never goes there. Times are local, with the day only when it is not today, and the full date with the time zone on hover. The provider views say how long ago something was. Keys are listed newest first, so a new key lands at the top and is marked.
- **Rejected:** `window.confirm` (cannot be styled or tested, and it blocks the page). A separate page for a new key.
- **Why:** A mis-click on a production key stops a caller at once. A reload logs me out ([D26](#d26-one-admin-key-with-failed-logins-limited-per-address)); filters in the query string are still there after it.

## Deployment

How a commit reaches the server is in [DEPLOYMENT.md](DEPLOYMENT.md). These are the choices behind it.

- **Build once in CI, pull by digest on the server.**
  - *Choice:* CI builds the image once on a native arm64 runner, scans that exact image, and pushes it to ghcr.io. The server only pulls it by digest and starts it. `deploy.sh` refuses an image whose baked-in `GIT_SHA` is not the commit.
  - *Rejected:* Building on the server, which is what I did first. It used the server's CPU and memory while the site was serving, the bytes that ran were not the bytes that were scanned, and a rollback only worked while an old image was still on the disk.
  - *Note:* The images are public, so the server needs no registry login. They hold no secret.
- **Push over ssh with a forced-command key.**
  - *Choice:* GitHub Actions uses a key that can only run `vm-deploy gateway`, which accepts `deploy <sha> <image>`, `rollback` and `status`. Each repo has its own key, and the app name comes from the `authorized_keys` line, so the gateway key cannot deploy Diablo.
  - *Rejected:* A pull agent that polls for new images (one more thing to run and secure, and its result would not show in the workflow run). Kubernetes (far more machinery than one 12 GB machine with two small stacks needs). A personal ssh key in GitHub (it can do anything).
  - *Why:* The workflow run shows the deploy, the check and the rollback in one place, and a leaked key can deploy only an image from my own registry path that is on `origin/main`.
- **Replace in place, behind a health gate.** The new container has to be healthy and report the new version, or `deploy.sh` puts the old one back. The alternative was two copies side by side: on one machine they would share the same ports and database and use the memory I keep free.
- **Caddy holds requests while the app is replaced.**
  - *Choice:* `lb_try_duration 15s` in the `Caddyfile`. When nothing answers on the app's port, Caddy keeps the request and tries again every 250 ms. 15 seconds are enough for the old version to finish its answers (10 s at most) and for the new one to start.
  - *Rejected:* A second copy of the app and a switch between the two. It closes the same gap of a few seconds, but the deploy script would have to know which copy is live.
  - *Cost:* When the app is really down, a visitor waits 15 seconds for the error.
- **Caddy closes an idle connection before the app does.**
  - *Choice:* `keepalive 1s` in the `Caddyfile`. Caddy keeps connections to the app open and uses them again, and the app closes them after 5 seconds without a request. A POST that Caddy sent in just that moment was lost and the visitor got a 502. Now Caddy gives a connection up after 1 second, so it never uses one that the app is closing.
  - *Measured:* I aimed 280 POSTs at that moment, on my laptop. Before, 43 failed. With the shorter time on Caddy's side, none.
- **Caddy compresses the page files, and a browser keeps them for a year.**
  - *Choice:* Only `/dashboard/assets/*`. These names contain a hash of the content, so a new version has new names and an old copy is never wrong. The page itself stays `no-cache`. On the first visit the script is a third of its size (342 KB become 112 KB on 29 December 2026), and on the next it is not loaded again.
  - *Not for answers:* They are event streams, and a compressor would hold the words back.
  - *Missing files:* The app answers a file it does not have with its start page. Caddy makes that a 404, or a browser would keep the start page under the name of a script.
- **One host-wide lock.** Both apps' `deploy.sh` take the same `flock` and wait up to 900 s. They share one Caddy and one Docker daemon, and a gateway deploy can recreate Caddy. Waiting is simpler than reasoning about every overlap.
- **Deploys never go backwards by accident.** A commit older than the running one is refused unless I say `--allow-older`, so a re-run of an old workflow cannot replace a newer version.
- **The running version is part of the check.** `/v1/status` reports `GIT_SHA`. Otherwise a deploy would look green while the old container still answers.
- **Deploy only from a push to this repo's `main`.** The deploy job is in `ci.yml` and needs every other job. My first version used a `workflow_run` trigger, which also matches a pull request from a fork whose branch is named `main`, so CI passing there would have deployed the fork's code to my server.
- **Backups on the server, copied to my Mac.** The dump runs every night and before a deploy that changes the migrations. `scripts/pull-backups.sh` copies the dumps and compares every checksum, and a restore test runs against a throwaway Postgres with no network. The alternative, a storage bucket, needs one more set of credentials on the server.
- **Free resources only, and DuckDNS.** The server is inside Oracle's free allowance. The account is on Pay As You Go to avoid capacity errors, with a quota policy and a budget alert. DuckDNS gives free host names that Let's Encrypt can issue certificates for.
- **The gateway owns Caddy and the monitoring stack.** One Caddy serves both host names, and Diablo adds its site block through the `caddy-sites/` folder. Diablo calls the gateway through Caddy's internal listener, so the gateway only sees an address Caddy wrote ([D26](#d26-one-admin-key-with-failed-logins-limited-per-address)).

## The public dashboard

The site's root is open to anyone. It shows what I measured, and then a working example: one panel sends one request at a time and shows the exact status, headers and JSON, and a button sends 45 requests over about 25 seconds through the real gateway path to two simulated providers. [API.md](API.md#public-no-auth) has the endpoints and their fields.

- **Measured numbers come from files.** The load test figures at the top are copied from result files by a script (`scripts/measured.py`), and a test in CI compares them. A typed number gets old and nobody notices. The script names its files: with "the newest file", one run on a busy laptop would be on the front page.
- **Only example data.** Every number below them comes from the gateway key in `DEMO_KEY`, so a visitor cannot see real tokens or keys. The rows carry no key, address or request id.
- **A simulated provider, zero real tokens.** The demo key uses the `demo-*` aliases, which go to `sim-a` and `sim-b`: the test mock, mounted inside the gateway at `/sim`, with 150 to 900 ms of latency and about 8% failures so errors and failover appear. `/sim` answers only callers on the same machine.
- **A run looks like real traffic.** Each request belongs to one of four made-up apps, and one of them sends a burst, so a per-user limit shows up as refused requests.
- **A visitor starts it.** Loading the page does not start a run, because every crawler would spend one.
- **The last run stays.** Rows of the example key go after 30 minutes, except those of the last finished run. At first everything went, and most visitors saw an empty page. A run counts as finished only when its last answer is in and it is written to `last_demo_runs`, so a run that a restart cuts off never replaces a whole one. A run in which every request was refused is not written either. Cleanup happens when somebody uses the page, so it needs no job of its own.
- **One run at a time.** A visitor who presses the button during a run watches that run. Two runs at once would mix in the per-minute limits of the key and make both look wrong.
- **One answer for the whole page.** The page gets the requests of the run and adds up its figures and charts itself. With one endpoint per chart, two of them could show a different moment.
- **Limits.** One run per address per minute and 50 a day. Single requests: 10 a minute per address and 60 a minute for all visitors together, because a limit per address alone does not hold against many addresses. Both refuse when Redis cannot count.
- **Answers are cached in memory** for 20 s, or 2 s while a run is going, so many visitors share one query.
- **No new index.** The query for a run reads the rows of the example key through the index on (key_id, created_at), and the cleanup keeps those few.
- **Postgres down gives a 503** (`stats_unavailable`) instead of old numbers.
