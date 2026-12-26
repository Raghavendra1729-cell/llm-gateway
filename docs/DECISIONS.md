# Decisions

Each entry: what I chose, the main alternative I rejected, and why. Limits I accept are listed at the end.

## D1. Token buckets in one Lua script
- **Choice:** A token bucket per key for requests and one for tokens, plus the daily budget, all checked and deducted by one Lua script on Redis `TIME`.
- **Rejected:** Fixed window (twice the limit across an edge), sliding window log (memory grows with traffic), three separate checks (a request failing the third is already charged for the first two).
- **Why:** Constant time, bursts allowed, a request can cost more than 1, and all-or-nothing is atomic.
- **Limit:** Capacity equals the per-minute limit, so up to about 2x the limit can pass in the first minute (a full bucket plus a minute of refill). That is how token buckets work.

## D2. Reserve tokens, then settle
- **Choice:** Before the call I take an estimate: characters of the whole body divided by 4, plus `max_tokens`. After the call I correct by the real usage. If the client sends neither `max_tokens` nor `max_completion_tokens`, I send `max_tokens = DEFAULT_MAX_TOKENS` upstream, the same amount I reserved.
- **Rejected:** Charging after the answer (100 parallel requests all start before any is charged). Refusing streaming.
- **Why:** The real count is known late. Sending the default upstream means the provider cannot produce more than I reserved.
- **Limit:** A low estimate can push the bucket below zero; the key just waits longer. Estimates are rough for non-English text.

## D3. Redis down or slow: fall back only when it refused
- **Choice:** If the connection was refused or the host did not resolve, no command reached Redis, so I use in-process buckets capped at `FALLBACK_RPM` (10) for requests and the per-user limit, and the request's token estimate for tokens. Anything else (timeout, dropped connection, no free pool connection) returns 503 `limiter_unavailable`. After a failure Redis is skipped for `REDIS_RETRY_S` (5 s).
- **Rejected:** Falling back on every error (a paused Redis later ran queued scripts and more than the limit passed). Blocking everything (Diablo would go down because of a cache server).
- **Why:** A refused connection means nothing happened. A timeout means Redis may still run my script, so I refuse for a few seconds rather than break the limit.
- **Limit:** Most real Redis trouble (failover, overload, partition) shows up as timeouts, so the gateway mostly fails closed, and the fallback covers the rarer "process gone, host up" case. A redis-py pool timeout sends no command but counts as "unsure", so local overload can cause 5 s of 503 for everyone (the 500 requests per second run of 2026-12-14 may have hit this: its Redis errors were probably pool exhaustion, but I did not confirm it, `docs/load-test.md`). In the Redis-stopped run of 2026-12-15 there were 256 such 503s before the fallback took over (`loadtest/results/failure-20261215-055137.jsonl`). In the 500 requests per second run of 2026-12-15 (`loadtest/results/20261215-083308.jsonl`) 6,129 requests got 503, but the file does not record the code, so I do not know whether this case was part of it. The daily budget is not checked in fallback. Fallback buckets are per process. `localhost` can resolve to two addresses and report one combined error, so the default `REDIS_URL` uses `127.0.0.1`.

## D4. Daily budget rebuilt lazily from Postgres
- **Choice:** If the budget key is missing in Redis, the limiter seeds it from today's tokens in `usage_records` with `SET NX` and checks again. The budget day is the UTC date from the app clock, not Redis `TIME`.
- **Rejected:** A startup rebuild job (Redis can lose data later).
- **Why:** It handles every way a key can go missing, and `NX` stops two seeds overwriting each other. The key and the Postgres sum use the same date, so a rebuild after midnight reads the new day.
- **Limit:** Requests still running and rows still in the usage queue are missing from a rebuild, so a key can spend those tokens again. Settle never leaves the counter below 0, which hides this undercount but does not fix it.

## D5. Per-user limit inside a key
- **Choice:** A key can have `user_rpm_limit`. A request with the OpenAI `user` field is also checked against a per-user bucket in the same script. It counts requests, not tokens. Code `user_rate_limit_exceeded`.
- **Rejected:** Limiting inside Diablo (limits would live in two places) or by client IP (the gateway only sees Diablo's IP).
- **Why:** Without it one noisy visitor uses the whole key bucket.
- **Limit:** I trust the key holder to send an honest user id. The key limit and daily budget still sit above it.

## D6. Key cache in Redis with HMAC names and a revoke tombstone
- **Choice:** A key record is cached 60 s under `key:` + HMAC-SHA256(`KEY_CACHE_SECRET`, sha256 of the key). With an empty secret it is random per process. Revoke writes a `revoked` marker and fills use `SET NX`, so a racing fill cannot bring back the active record.
- **Rejected:** Plain sha256 names (someone who writes to Redis could plant a record for a token they choose). Signing the values (more code than the smallest sound fix). Dropping the cache: every request would then depend on Postgres, which defeats the usage buffer for short Postgres outages.
- **Why:** With HMAC names a planted record is never found for a chosen token. Revoking a leaked key has to work at once.
- **Limit:** Set `KEY_CACHE_SECRET` when several processes share Redis. Someone with Redis write access can still overwrite entries or delete budgets, so Redis is published on 127.0.0.1 only. If Redis is down when a key is changed the admin call answers 503 `cache_unavailable`, for a revoke, a re-enable and a limit change alike. A limit change uses a plain delete, so a lookup that read Postgres just before it can keep the old limits for up to 60 s.

## D7. Health checks and a count-based breaker
- **Choice:** Ping each health URL every 5 s: two failures mark it down, one success marks it up. Separately the breaker opens after 5 real failures in 30 s, for 20 s, then lets one trial through. Each breaker has a generation number so an old request cannot close or reopen it.
- **Rejected:** Only pings (a provider can answer `/health` and fail real calls). Only a breaker (the first requests after the Mac sleeps pay for it).
- **Why:** The ping finds "Mac is off" early, the breaker finds what the ping misses.
- **Limit:** The threshold is a count with no minimum volume or failure ratio, so at high traffic a tiny error rate can open it. A failure-rate breaker is the usual fix. One good ping marks a provider up, so a flapping provider flips every few seconds. State is per process and starts as "unknown, treated as up".

## D8. What counts against the breaker
- **Choice:** Only provider faults: connection errors, timeouts, 5xx, empty or broken answers, a 200 with a provider-side `error`, a stream cut mid-way. A 429 means busy: fail over, no count. A 404 fails over without counting and logs an error. Any other 4xx (and a 200 whose error the request caused) fails over without counting; if nothing else answers, the caller gets `upstream_rejected` with that status. The caller gets the error of the last failure.
- **Rejected:** Counting every non-2xx (one caller sending bad bodies could take the provider from everyone).
- **Why:** The breaker is shared by all keys.
- **Limit:** A caller who can trigger 5xx on demand can open it for everyone. Their rate limit bounds how fast.

## D9. Credential errors keep a provider down
- **Choice:** A 401, 402 or 403 marks the provider down, fails over and logs an error. It works even without a health URL. It stays down until I enable it in the admin API or restart; pings do not bring it back.
- **Rejected:** Letting a good ping clear it. Pings carry no credential, so they cannot tell whether the key was fixed, and the provider would flap down and up every few seconds.
- **Why:** It is my misconfiguration or an empty account. Retrying changes nothing.

## D10. Provider capabilities and request-based skipping
- **Choice:** `providers.yaml` can set `supports: [response_format, tools]` per provider (default both; sasta has none). A request uses tools when `tools` or `functions` is non-empty, and response_format when it is not `{"type": "text"}`. Routing skips providers that lack a used capability. If no provider in the alias has it: 400 `invalid_request` naming it. If some do but none of them is usable right now (for example `hf` has no token), the caller gets 503 `no_provider_available`.
- **Rejected:** Stripping the fields before sending (the caller asked for JSON or tool calls and would silently get plain text). Sending them anyway works too, since a provider 4xx fails over (D8), but it costs a wasted call every time.
- **Why:** The failure is known in advance.

## D11. No retry after the stream started
- **Choice:** Send an error event and `[DONE]`, record partial usage.
- **Rejected:** Continue on another provider (mixed text from a different model).
- **Why:** Failover is only safe while the client has seen nothing.
- An error event the provider sends in the middle of a stream ends it the same way, and the row says `stream_error`. The breaker counts it only when the provider was at fault.

## D11b. A connection pool per provider
- **Choice:** Every provider address has its own 500 connections. A request that gets none within 1 second goes to the next provider, and gets 503 with `Retry-After` when there is none. A full pool is our own limit, so it never counts against the breaker or the health check.
- **Rejected:** One shared pool, which is what I had. A provider that hangs takes every connection, and the healthy one behind it times out while waiting for its own ([incidents.md](incidents.md)).
- **Limit:** There is no cap per key. What bounds one key is its requests and tokens per minute, and `USAGE_BUFFER_MAX` (1000) bounds all requests in flight together.

## D12. A client that leaves is cancelled upstream, but still pays
- **Choice:** On disconnect I cancel the provider call. If the provider had the request and nothing reached the client, the whole reservation is kept. A stream that relayed text is charged what was streamed, at least the prompt estimate. Only a request that never reached a provider is refunded, including its request and per-user allowance. Row status `client_cancelled`.
- **Rejected:** Refunding everything (hang up and never use limits).
- **Why:** The provider may already be spending tokens.
- **Limit:** Requests admitted by the in-process fallback are not refunded.

## D13. One usage row per request
- **Choice:** A gateway id (`gw_` plus uuid) is unique in `usage_records`; the row is written once, after the response, with a duplicate-ignoring insert. The client's `X-Request-Id` goes in a separate column. Stream usage comes from the provider (`include_usage`); my estimate is the fallback, marked `tokens_estimated`. A stream ends `ok` only after `[DONE]`; other errors are `stream_error`. `ttft_ms` is time to the first chunk with output.
- **Rejected:** The client's id as unique key (honest repeats lose a row).
- **Why:** Failover belongs to one request and one row.

## D14. Usage queue as back-pressure
- **Choice:** Admission reserves a slot in a bounded in-process queue (`USAGE_BUFFER_MAX`). If rows plus held slots reach it, the request gets 503 `usage_backlog_full`. At the end the row fills its slot with `put_nowait`, which cannot fail. A background task writes batches and retries.
- **Rejected:** Writing in the request (fails when Postgres is down). Checking only "is the queue full" at admission (688 rows lost in one overload run, `incidents.md`). `await queue.put()` at the end (unsafe during cancellation).
- **Why:** I chose accounting over availability: when Postgres is down long enough, new requests get 503 rather than run unrecorded.
- **Limit:** The cap also limits in-flight requests per process. Rows in memory are lost on a crash. A local append-only spool is the real fix; not built.

## D15. Refused requests are counters, not rows
- **Choice:** Per-minute counts in `refused_requests (minute, key_id, status, count)`, kept in process and flushed every `REFUSALS_FLUSH_S` (5 s) in one upsert; retried if the write fails; flushed on shutdown. Statuses: `rate_limited`, `user_rate_limited`, `budget_exceeded`, `limiter_unavailable`, `usage_backlog_full`. Shown in `/admin/usage/summary` and `GET /admin/refusals`.
- **Rejected:** One row per refusal (a key holder could write rows as fast as they send requests).
- **Why:** At most one row per key, reason and minute.
- **Limit:** Counters are lost on a crash.

## D16. Graceful shutdown
- **Choice:** uvicorn `--timeout-graceful-shutdown 10`, Compose `stop_grace_period: 30s`. Open streams are cancelled after 10 s, their rows written, the usage queue and refusal counters flushed. `tests/integration/test_shutdown.py` covers it.
- **Rejected:** uvicorn's default, which waits for every stream to end. Docker kills the container after its own 10 s, so a long stream was killed before its row was written.
- **Why:** A normal restart should lose no accounting. A crash still can (D14).

## D17. One cleanup path
- **Choice:** `Call.close` is the only place a call is finished (row queued, limits settled) or released on failure. The route registers it with the middleware's per-request cleanup, which runs in a `finally`.
- **Rejected:** Cleanup in the streaming response or a background task (a request cancelled before the response starts kept its slot).
- **Why:** One place to reason about. `gateway_usage_slots_held` in `/metrics` shows a leak.

## D18. Aliases: main, small, mock
- **Choice:** Clients ask for an alias; `providers.yaml` maps it. `main` = hf then sasta, `small` = sasta then hf, `mock` = mock then mock-b (tests and demos). A provider with an empty `api_key_env` is skipped. With no usable real provider the caller gets 503 `no_provider_available`.
- **Rejected:** The mock inside `main`/`small` (a demo could look real).
- **Why:** I can change providers without touching Diablo.
- **Limit:** Diablo sends `main` for its chat turns and `small` for one short email-cleanup call, so once `HF_TOKEN` is set every chat turn tries Hugging Face first and spends credit. The automated tests only reach a local stand-in for Hugging Face; the only record of real answers in the repo is the requests screenshot in the README (2026-12-15, with my own token). Different providers give different models.

## D19. I removed the response cache
- **Choice:** No cache (header, `CACHE_TTL_S`, metric, `cache_hit` column gone).
- **Rejected:** Keeping it, or a semantic or stream cache.
- **Why:** Diablo streams at temperature above 0, so it never hit. It also stored answer text in Redis, against D20.

## D20. What is logged and stored
- **Choice:** Sizes, ids, timings, status, key prefix. No prompt or answer text, ever.
- **Why:** Diablo visitors type free text; I do not want it in a second system.

## D21. Public endpoints
- **Choice:** `/v1/status` is open and shows the running version and, per provider, only name, usable and last seen. `/metrics` needs `Authorization: Bearer <METRICS_TOKEN>` (scheme in any case) when it is set and is open when it is empty, with a warning at startup.
- **Rejected:** Full admin view on public status. Closing `/metrics` when the token is empty: on a laptop Prometheus and the tests scrape it without one, and closing it would need a second setting to open it again.
- **Why:** Public endpoints show nothing per key. Metrics have no key or user labels either.
- **Limit:** A deploy that forgets `METRICS_TOKEN` publishes traffic and error counts. The `Caddyfile` in the repo does not pass `/metrics` through, so this needs two mistakes.

## D22. Stack
- **Choice:** Python 3.13 and FastAPI, asyncpg with hand-written SQL and numbered migrations, one VM with Compose (nothing hosted yet), a real mock provider with runtime controls, k6 for load.
- **Rejected:** Go (learning cost), an ORM and Alembic (three tables), Kubernetes, patching HTTP in tests, a Python load tool (it could be the bottleneck).
- **Why:** Smallest real thing. Postgres, Redis and both mocks publish on 127.0.0.1 only.
- **Limit:** Single process: breaker, health, fallback buckets, refusal counters and the usage queue are per process.

## D23. Dashboard: provider lanes instead of a chart
- **Choice:** One row per provider: state, breaker, 60 small SVG bars for the last 60 minutes on one scale. State words come from `lib/providerStatus.ts`.
- **Rejected:** Recharts stacked area (default look, biggest dependency).
- **Why:** A failover shows as bars stopping in `mock` and starting in `mock-b`.
- **Limit:** Lanes poll every 5 s. The Overview shows a Refused figure and lane from the summary's `refused` counts.

## D24. Dashboard: one live indicator
- **Choice:** A top-bar dot reads the TanStack Query cache: "Live, updated 3 s ago" or "Reconnecting". A red banner only shows when a page has no data yet. Data older than 15 s is dimmed.
- **Rejected:** A banner per failed section (two on the overview, both read by screen readers).
- **Why:** One place answers "is this live", and old numbers stay on screen.

## D25. Rate limits and budgets live in the gateway, not in the callers
- **Choice:** Limits (requests and tokens per minute, per-user, daily budget) belong to the gateway key and are checked there, before any provider is called.
- **Rejected:** A limiter inside Diablo and one inside Sasta Ollama, each with its own counters.
- **Why:** Both projects call models, and the provider's cost and capacity are shared, so one budget per key has to be counted in one place. A limit inside each app cannot see what the other spent, cannot stop a leaked key (the gateway can revoke it at once), and would need the same code twice. A caller that is slow or buggy cannot skip a limit that it does not enforce itself.
- **Limit:** Every call now depends on the gateway and on Redis for the check (D3 says what happens when Redis is down). The apps still need to handle a 429 and read `Retry-After`.

## D26. One admin key, with failed logins limited per address
- **Choice:** The dashboard and admin API use one `ADMIN_KEY` sent in the `X-Admin-Key` header, never in a URL. It is compared as sha256 digests with `hmac.compare_digest`, so neither the content nor the length leaks through timing. A key shorter than 32 characters (or none) turns the admin API off: every `/admin` call gets 503 `admin_disabled` and startup logs a warning. Every admin call first reserves one attempt from a per-address token bucket of 10 that refills one per minute, in one Redis script call that checks and takes together. If none is left the call gets 429 `admin_login_limited` with `Retry-After` and the key is not looked at. A right key gives the attempt back, so the dashboard's polling never uses the budget; a wrong or missing one keeps it and gets 401. The bucket is the limiter's own code: the same Lua helpers as the key buckets (`bucket.lua`), the same Redis guard, and the same in-process `BucketMap` when Redis fails. The client address is the socket peer unless `TRUST_X_FORWARDED_FOR=true`; then it is the last entry of `X-Forwarded-For`, the one my proxy adds. uvicorn runs with `--no-proxy-headers` so this setting is the only place that decides. The dashboard logs in with `GET /admin/session`, which does not touch Postgres, keeps the key in React state only, drops it on logout and on any 401, and stops its polling when it does. Key and provider changes are logged as `admin action` with the client address (never the key). Admin answers carry `Cache-Control: no-store`; the dashboard is sent with `X-Frame-Options: DENY` and a CSP with `frame-ancestors 'none'` and scripts from the same origin only; there is no CORS, so another site cannot call the admin API from a browser. FastAPI's `/docs`, `/redoc` and `/openapi.json` are off unless `API_DOCS=true`.
- **Rejected:** User accounts, passwords, OAuth or a sessions table (one person uses this). A cookie from a `POST /admin/login`: it would keep the key out of page memory, but brings CSRF and a session store to think about; a header cannot be sent by another site, and the CSP keeps foreign scripts off the page. `localStorage` (any script on the origin can read it and it outlives the tab). Checking and charging in two calls (parallel wrong keys all passed the check before any was charged). Letting the right key in while the address is limited: then every guess is still tested and the right one still works, so the limit stops nothing. Counting every call (the dashboard polls every 5 s). Failing closed when Redis is down.
- **Why:** The real protection is the key: 32 random characters from `secrets.token_urlsafe` is about 190 bits, which no number of HTTP requests gets through. The limit is a second layer for a weaker key and turns floods of guesses into cheap 429s. When Redis is down or slow I fall back to the in-process bucket for every kind of failure, unlike D3: a few extra attempts during a Redis problem cost nothing, while refusing everyone would lock me out when I need the dashboard most.
- **Limit:** Someone sharing my address (same Wi-Fi or NAT) can lock me out of the dashboard by sending wrong keys: up to 10 minutes after they stop, since the bucket refills one attempt a minute. Behind a proxy with `TRUST_X_FORWARDED_FOR` off, every visitor shares the proxy's bucket, so anyone on the internet can do that. If it is on while the gateway port is also reachable directly, a caller can pick a new address for every guess. A Redis timeout on a script that did run charges that attempt twice. Only the length of the key is checked, not how random it is. The fallback bucket is per process. A reload logs me out.

## D27. Dashboard: confirm what stops traffic, keep filters in the URL
- **Choice:** Disabling a key or a provider asks once, inline, and says what will happen; enabling does not ask. Request filters, the refusal reason and the key search live in the query string, so a reload or a shared link keeps them; the admin key never goes there. Every time on the page uses one format: the time alone for today, with the day otherwise, local time, and the full date with the time zone on hover. Keys are listed newest first, so a new key lands at the top and is marked.
- **Rejected:** `window.confirm` (cannot be styled or tested, and it blocks the page). A separate page for a new key.
- **Why:** A mis-click on a production key stops a caller at once. A reload logs me out (D26); filters in the query string are still there after it.
- **Limit:** The key search runs in the browser over the whole list, which is fine for tens of keys.

## Deployment

How a commit reaches the VM is in [DEPLOYMENT.md](DEPLOYMENT.md). These are the choices behind it.

- **Build once in CI, pull by digest on the VM.**
  - *Choice:* CI builds the image once on a native arm64 runner, scans that exact image with Trivy, and pushes it to ghcr.io. The VM only pulls it by digest and starts it. `deploy.sh` also refuses an image whose baked-in `GIT_SHA` is not the commit.
  - *Rejected:* Building on the VM, which is what I did first (`gateway-local:<sha>`). It used the VM's CPU and memory while the site was serving, the bytes that ran were not the bytes that were scanned, and a rollback only worked while an old image was still on the disk. The image job runs on a native arm64 runner, not under emulation, so the image that is scanned is the arm64 image that runs.
  - *Cost:* The images are public, so there is no registry login on the VM. There is nothing secret in them, but anyone can pull them.
- **Push over ssh with a forced-command key, not a pull agent or Kubernetes.**
  - *Choice:* GitHub Actions runs ssh with a key that can only run `vm-deploy gateway`, which accepts `deploy <sha> <image>`, `rollback` and `status`. Each repo has its own key, and the app name comes from the `authorized_keys` line, so the gateway key cannot deploy Diablo.
  - *Rejected:* A pull agent on the VM that polls for new images (one more thing to run and secure, and the deploy result would not show in the workflow run). Kubernetes (far more machinery than one 12 GB VM with two small stacks needs). A personal ssh key in GitHub (it can do anything).
  - *Why:* The workflow run shows the result of the deploy, the verify and the rollback in one place, and a leaked key can deploy only an image from my own registry path that is on `origin/main`.
- **One host-wide lock.** `deploy.sh` of both apps takes the same `flock` and waits up to 900 s. The two apps share one VM, one Caddy and one Docker daemon, and a gateway deploy can recreate Caddy, so two deploys at once could leave either of them half done. Waiting is simpler than reasoning about every overlap.
- **Deploys never go backwards by accident.** A commit older than the running one is refused (exit 3) unless I say `--allow-older`. Two pushes in quick succession, or a re-run of an old workflow, cannot replace a newer version.
- **The running version is part of the check.** `/v1/status` reports `GIT_SHA`, so the smoke test on the VM and the public check in the workflow can tell the new version from the old one answering. A deploy that "succeeds" while the old container still serves would otherwise look green.
- **No blue/green or canary on one VM.** There is one machine and one gateway container, so a second copy would have to share the same ports and database, and it would use RAM and CPU I want to leave free. What I have instead is a health gate, a smoke test that checks the version, and an automatic rollback. The price is seconds of failed requests on every deploy ([DEPLOYMENT.md](DEPLOYMENT.md#what-this-is-not)).
- **Backups on the VM, plus a manual pull.** The dump runs from cron and before a deploy that changes the migrations, and I copy dumps to my Mac by hand with rsync. A real off-site copy would need a bucket and its credentials, which I did not set up. A restore test runs against a throwaway Postgres with no network.
- **Free tier only, and DuckDNS.** The VM is an Always Free shape. The account is on Pay As You Go only to avoid capacity errors, and a quota policy caps it at the free amounts and a budget alert watches it. DuckDNS gives free host names that Let's Encrypt can issue certificates for. The cost is that I do not own the domain and that Oracle's treatment of an idle Pay As You Go instance is something I have not verified.
- **Alertmanager without an external receiver.** Alertmanager runs and handles grouping and inhibit rules, with the root receiver set to `none`, so alerts show on the Alertmanager and Prometheus pages and nothing is sent outside the VM. Sending alerts out needs an external receiver and its secret (`ALERT_WEBHOOK_URL`), so for a demo on one VM I keep the receiver off and rely on the scheduled outside check in GitHub (`uptime.yml`), which emails me on a failed run. This is a limit.
- **Solo pull request flow.** I push straight to `main`. Pull requests and branch protection are not enforced, because there is one person. CI still has to pass before the image is pushed and before the deploy job runs, so the gate is on the artifact, not on the branch.
- **Deploy only from a push to this repo's `main`.** The deploy job is in `ci.yml` and needs every other job. It runs only for a push event on `main`, and only when the repository variable `DEPLOY_ENABLED` is `true`. `deploy.yml` is called by it, or started by hand from `main` (`workflow_dispatch`); it uses the `production` environment, and every workflow sets `permissions` to the minimum. Every action is pinned to a commit. I do not use a `workflow_run` trigger: it also matches a pull request from a fork whose branch is named `main`, and CI passing on such a PR would deploy the fork's code to my VM over ssh. (The first version of this deploy did use it, which is why I changed it.)
- **The gateway owns Caddy and the monitoring stack.** One Caddy serves both host names, so the gateway project holds it, and Diablo adds its site block through the `caddy-sites/` folder. Diablo calls the gateway through Caddy's internal listener, not directly, so the gateway only sees an address Caddy wrote (D26). The cost is that a gateway deploy can recreate Caddy, and Diablo's site is briefly down with it.

## Limits I accept
- Up to 2x the limit in the first minute (D1).
- Mostly fail-closed on Redis trouble; pool timeout can give 5 s of 503 (D3).
- Budget rebuild undercount and no budget check in fallback (D3, D4).
- User limit trusts the sent user id (D5).
- Redis write access can overwrite cache entries (D6).
- Count-based breaker, one-ping recovery (D7); on-demand 5xx can open it (D8).
- Rows in memory and refusal counters die with the process (D14, D15).
- Everything is per process (D22).
- No cap on open streams per key.
- No automated test reaches the real Hugging Face service (D18).
- Anyone sharing my address can lock me out of the dashboard for up to 10 minutes (D26).
- One VM: every deploy restarts the gateway container; no blue/green, no canary, no staging. No external alert receiver. Backups are on the same VM unless I copy them. The images on ghcr.io are public (Deployment).

## The public dashboard

The site's root (the bare domain redirects to `/dashboard/`) is a working example anyone can open without logging in. It starts empty, with a button that starts a run of 45 requests, spread over about 25 seconds, through the real gateway path (key check, limits, routing, failover, usage rows, metrics). A simulated provider answers them, so the page then fills with totals, latency, the time the gateway itself added, tokens by model, a chart in 5 second slots, the two simulated providers and their events, refused requests and a request list. A second panel sends one request at a time and shows the exact status, headers and JSON, also for a broken provider, a wrong model and a wrong key. It only reads. My real traffic, Diablo's, is visible only on the admin pages behind the admin key. The page reads `GET /public/summary`, `/public/timeseries`, `/public/providers` and `/public/requests?limit=&cursor=`, the button calls `POST /public/demo` and then follows `GET /public/demo/{run_id}` for progress, and the single requests are `POST /public/try`; [API.md](API.md#public-no-auth) has the fields.

Why it looks like this:

- **Only example data.** Every public number comes from the gateway key in `DEMO_KEY` (found by its hash), so a visitor cannot see real prompts, tokens or keys. Without that key every number is zero.
- **Simulated provider, zero real tokens.** The demo key uses the aliases `demo-fast`, `demo-chat` and `demo-long`, which go to `sim-a` and `sim-b`: the test mock mounted inside the gateway at `/sim`, with 150 to 900 ms of latency and about 8 % failures so errors and failover appear. `/sim` answers only callers on the same machine and gives everyone else 404.
- **A run looks like real traffic.** Each request is labelled as one of four made-up apps (`support-bot`, `search`, `summarizer`, `chat-app`) with prompts and lengths that differ per app, and `chat-app` sends a burst so a per-user limit on the demo key shows up as refused requests. The run starts in the background and the page follows its progress; nothing waits on the 25 seconds.
- **Nothing is seeded by itself.** Loading the page does not start a run, because every crawler or passer-by would otherwise spend a run and a slot of the daily cap.
- **Each run replaces the last.** The page sends the previous `run_id` with the next press, and that run's rows (and only the demo key's rows) are deleted. Anything older than 30 minutes is deleted too, at most once a minute, when the summary loads or a run starts, so cleanup has no job of its own.
- **The chart covers two minutes, not a day.** Example rows live 30 minutes, so a 24 hour chart was one bar and 23 empty slots.
- **The single requests have one limit for all visitors together**, 60 a minute, next to 10 a minute per address, because a limit per address alone does not hold against many addresses. It refuses when Redis cannot count. They drop the cached numbers at most every 2 seconds, so they cannot switch the cache off.
- **Demo limits.** One run per address per minute and 50 runs a day, both counted in Redis, and the button refuses to run when Redis cannot be read. Without `DEMO_KEY` it answers 503 `demo_disabled`.
- **Nothing sensitive is stored.** The gateway never saves prompts or answers, only counts and timings. Rows show the key as `demo`; there are no IP addresses, no request ids (the client request id is chosen by the caller) and no provider event `detail`, which can hold upstream error text.
- **Answers are cached in memory for 20 seconds (10 for the request list), or 2 seconds while a run is going.** The VM has 2 CPUs and the page is open to everyone, so many visitors share one query per endpoint.
- **The request list goes back 500 rows and no further**, so no reader can walk the whole table.
- **No new index.** Every public query filters on the demo key, and the existing indexes cover that: on my local copy with 260,000 rows, the all-time count used `usage_records_key_created` (0.9 ms) and the 24-hour query used `usage_records_created` (0.1 ms), checked with `EXPLAIN ANALYZE`. The paged list uses the primary key.
- **Postgres down gives a 503** (`stats_unavailable`) instead of old or made-up numbers.
