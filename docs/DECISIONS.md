# Decisions

Each entry says what I chose, what I rejected, why, and what it costs. How the parts behave step by step is in [ARCHITECTURE.md](ARCHITECTURE.md).

## D1. Token buckets in one Lua script

- **Choice:** A token bucket per key for requests and one for tokens, plus the daily budget, all checked and deducted by one Lua script in Redis.
- **Rejected:** Fixed window (twice the limit across an edge), sliding window log (memory grows with traffic), three separate checks (a request failing the third is already charged for the first two).
- **Why:** Constant time, bursts allowed, a request can cost more than 1, and the script takes from all limits or from none.
- **Cost:** The capacity equals the per-minute limit, so a full bucket plus a minute of refill lets up to about twice the limit through in the first minute.

## D2. Reserve tokens, then settle

- **Choice:** Before the call I reserve an estimate of the tokens, and after the call I correct it by the real usage. If the client sends no `max_tokens`, I send `DEFAULT_MAX_TOKENS` upstream, the same amount I reserved.
- **Rejected:** Charging after the answer (100 parallel requests all start before any is charged).
- **Why:** The real count is known late. Sending the default upstream means the provider cannot produce more than I reserved.
- **Cost:** Until the answer is there, a large `max_tokens` holds more of the limit than it needs. A low estimate can push the bucket below zero, and the key then waits longer.

## D3. Redis down or slow: fall back only when it refused

- **Choice:** If the connection was refused or the host did not resolve, no command reached Redis, so buckets in the gateway's own memory take over. Anything else (a timeout, a dropped connection) gives a 503 `limiter_unavailable`. Both ways are drawn in [ARCHITECTURE.md](ARCHITECTURE.md#when-redis-refuses-or-hangs).
- **Rejected:** Falling back on every error (a paused Redis later ran queued scripts and more than the limit passed). Blocking everything (Diablo would go down because of a cache server).
- **Why:** A refused connection means nothing happened. A timeout means Redis may still run my script, so I refuse for a few seconds rather than break the limit.
- **Cost:** The fallback does not check the daily budget, and its buckets are per process.

## D4. Daily budget rebuilt lazily from Postgres

- **Choice:** If the budget counter is missing in Redis, the limiter sets it from today's rows in `usage_records` and checks again.
- **Rejected:** A job at startup (Redis can lose data later).
- **Why:** It handles every way the counter can go missing, also the start of a new day. `SET NX` stops two requests from overwriting each other.
- **Cost:** The first request of a key each day needs Postgres. When that cannot be read, the answer is 503 `budget_unavailable`.

## D5. Per-user limit inside a key

- **Choice:** A key can have `user_rpm_limit`. A request with the OpenAI `user` field is then also checked against a bucket for that user, in the same script. It counts requests, not tokens.
- **Rejected:** Limiting inside Diablo (limits would live in two places) or by client IP (the gateway only sees Diablo's IP).
- **Why:** Without it one noisy visitor uses the whole key bucket.
- **Cost:** The key holder sends the user id, and the gateway has to believe it. The key's own limit and daily budget still sit above it.

## D6. Key cache in Redis with HMAC names and a revoke tombstone

- **Choice:** A key record is cached for 60 s. Its name in Redis is an HMAC of the key's hash, made with the secret `KEY_CACHE_SECRET`. Turning a key off writes a `revoked` marker in its place, and a lookup only writes where nothing is (`SET NX`).
- **Rejected:** Plain sha256 names (someone who can write to Redis could plant a record for a token they choose). Just deleting the record (a lookup at the same moment could bring the active one back). No cache (every request would then depend on Postgres).
- **Why:** Revoking a leaked key has to work at once, and a planted record is never found.
- **Cost:** If Redis is down when I change a key, the admin call answers 503 `cache_unavailable`: Postgres has the change, but an old record may still be in the cache. Processes that share Redis need the same secret, because an empty one is random per process.

## D7. Health checks and a count-based breaker

- **Choice:** Ping each health URL every 5 s, and skip a provider after two failures. Separately a breaker opens after 5 real failures in 30 s.
- **Rejected:** Only pings (a provider can answer `/health` and fail real calls). Only a breaker (the first requests after the Mac sleeps pay for it).
- **Why:** The ping finds "Mac is off" early, the breaker finds what the ping misses.
- **Cost:** The state is per process and starts as unknown, which routing treats as up.

## D8. What counts against the breaker

- **Choice:** Only faults of the provider: connection errors, timeouts, 5xx, empty or broken answers, a stream cut in the middle. A 429 or another 4xx moves the request to the next provider without counting.
- **Rejected:** Counting every non-2xx (one caller sending bad bodies could take the provider from everyone).
- **Why:** The breaker is shared by all keys. For the same reason a body that cannot be sent on as JSON is a 400 before a provider is chosen ([incidents.md](incidents.md#a-bad-number-in-one-request-opened-the-breaker-for-everyone)).
- **Cost:** A provider that only says 429 is still asked first by every request.

## D9. Credential errors keep a provider down

- **Choice:** A 401, 402 or 403 marks the provider down until I enable it in the admin API or restart. This works without a health URL too.
- **Rejected:** Letting a good ping clear it. Pings carry no credential, so the provider would flap down and up every few seconds.
- **Why:** It is my misconfiguration or an empty account. Retrying changes nothing.
- **Cost:** When the account works again, I have to enable the provider by hand.

## D10. Provider capabilities and request-based skipping

- **Choice:** The providers file says which providers support `response_format` and `tools` (default both, Sasta Ollama has none). Routing skips a provider that lacks what the request uses. If no provider of the alias has it, the caller gets a 400 that names it.
- **Rejected:** Stripping the fields before sending (the caller asked for JSON or tool calls and would silently get plain text). Sending them anyway works too, since a provider 4xx fails over ([D8](#d8-what-counts-against-the-breaker)), but it costs a wasted call every time.
- **Why:** The failure is known in advance.

## D11. No retry after the stream started

- **Choice:** When a stream breaks in the middle, I send an error event and `[DONE]` and record the partial usage.
- **Rejected:** Continue on another provider (mixed text from a different model).
- **Why:** Failover is only safe while the client has seen nothing.
- **Cost:** The client has half an answer and has to ask again.

## D11b. A connection pool per provider

- **Choice:** Every provider address has its own 500 connections. A request that gets none within 1 second goes to the next provider, and gets 503 with `Retry-After` when there is none.
- **Rejected:** One shared pool, which is what I had. A provider that hangs takes every connection, and the healthy one behind it times out while waiting for its own ([incidents.md](incidents.md#a-hung-provider-also-took-down-the-healthy-one-behind-it)).
- **Why:** Now a provider that hangs can only block itself. A full pool is my own limit, so it never counts against the breaker or the health check.
- **Cost:** The gateway can hold more connections in total. `USAGE_BUFFER_MAX` (1000) bounds all requests in flight together.

## D12. A client that leaves is cancelled upstream, but still pays

- **Choice:** On disconnect I cancel the provider call. If the provider had the request and nothing reached the client, the key pays the whole reservation. A stream pays for what was sent. Only a request that never reached a provider is refunded.
- **Rejected:** Refunding everything (hang up and never use limits).
- **Why:** The provider may already be spending tokens.
- **Cost:** A client that leaves early can pay for more than was produced.

## D13. One usage row per request

- **Choice:** The gateway makes its own id for each request, unique in `usage_records`. The row is written once, after the response, and a second insert is ignored. The client's `X-Request-Id` goes in a separate column.
- **Rejected:** The client's id as unique key (honest repeats lose a row).
- **Why:** Failover belongs to one request and one row.
- **Cost:** The row names only the last provider, and how many failed before it.

## D14. Usage queue as back-pressure

- **Choice:** Before the call a request reserves a place in a bounded queue in memory (`USAGE_BUFFER_MAX`). At the end its row takes that place, which cannot fail, and a background task writes batches and retries. When rows plus reserved places reach the limit, a new request gets 503 `usage_backlog_full`.
- **Rejected:** Writing in the request (fails when Postgres is down). Checking only "is the queue full" before the call (688 rows lost in one overload run, [incidents.md](incidents.md#usage-rows-lost-when-the-gateway-was-overloaded)).
- **Why:** I chose accounting over availability: when Postgres is down long enough, new requests get 503 rather than run unrecorded.
- **Cost:** The limit also bounds the requests in flight per process, and a kill loses the rows that are still in memory.

## D15. Refused requests are counters, not rows

- **Choice:** `refused_requests` has one counter per minute, key and reason. The gateway counts in memory and adds the counts to the table every 5 s (`REFUSALS_FLUSH_S`). After a failed write it tries again.
- **Rejected:** One row per refusal (a key holder could write rows as fast as they send requests).
- **Why:** At most one row per key, reason and minute.
- **Cost:** I cannot look up a single refused request.

## D16. Graceful shutdown

- **Choice:** At a stop, open streams get 10 s (`--timeout-graceful-shutdown 10`) and are then cancelled. The gateway waits up to 2 s for their rows, and then writes the usage queue and the refusal counters. Docker kills it only after 30 s (`stop_grace_period`).
- **Rejected:** uvicorn's default, which waits for every stream to end. Docker kills the container after its own 10 s, so a long stream was killed before its row was written.
- **Why:** A normal restart should lose no accounting.
- **Cost:** A restart cuts a stream that needs longer than 10 s.

## D17. One cleanup path

- **Choice:** `Call.close` ends every call, however the request ended: it queues the row and settles the limits, or gives the place back. The middleware runs it in a `finally`.
- **Rejected:** Cleanup in the streaming response or a background task (a request cancelled before the response starts kept its place in the queue).
- **Why:** One place to reason about. `gateway_usage_slots_held` in `/metrics` shows a leak.

## D18. Aliases: main, small, mock

- **Choice:** Clients ask for an alias, and the providers file says what stands behind it. On my laptop (`providers.yaml`) `main` is Hugging Face then Sasta Ollama, `small` is the other way round, and `mock` is for tests and demos. On the server (`providers.prod.yaml`) `main` and `small` go to Hugging Face only. A provider whose key variable is empty is skipped.
- **Rejected:** The mock inside `main` or `small` (a demo could look real).
- **Why:** I can change providers without touching Diablo.
- **Cost:** On the server there is no second provider for real requests, so when Hugging Face fails the caller gets the error.

## D19. I removed the response cache

- **Choice:** No cache of answers.
- **Rejected:** Keeping it, or a semantic or stream cache.
- **Why:** Diablo streams at temperature above 0, so it never hit. It also stored answer text in Redis, against D20.
- **Cost:** The same question costs tokens again.

## D20. What is logged and stored

- **Choice:** Sizes, ids, timings, status, key prefix. No prompt or answer text, ever.
- **Why:** Diablo visitors type free text; I do not want it in a second system.
- **Cost:** I cannot read later what a failed request asked.

## D21. Public endpoints

- **Choice:** `/v1/status` is open and shows the running version and, per provider, only name, healthy, state and last seen. `/metrics` needs the token in `METRICS_TOKEN` when that is set. When it is empty, `/metrics` is open and the gateway logs a warning at startup.
- **Rejected:** Full admin view on public status. Closing `/metrics` when the token is empty: on a laptop Prometheus and the tests scrape it without one.
- **Why:** Public endpoints show nothing per key. Metrics have no key or user labels either.
- **Cost:** The token must not be forgotten on a public host. As a second layer, the `Caddyfile` answers 404 for `/metrics`.

## D22. Stack

- **Choice:** Python 3.13 and FastAPI, asyncpg with hand-written SQL and numbered migrations, one VM with Compose, a real mock provider with runtime controls, k6 for load.
- **Rejected:** Go (learning cost), an ORM and Alembic (five tables), Kubernetes (made for many servers, I have one), patching HTTP in tests, a Python load tool (it could be the bottleneck).
- **Why:** Smallest real thing.
- **Cost:** It is a single process, so one CPU core is the limit ([load-test.md](load-test.md#load-15-december-2026)). The breaker, health, fallback buckets, refusal counters and the usage queue are per process.

## D23. Dashboard: provider lanes instead of a chart

- **Choice:** One row per provider: its state, and 60 small bars for the last 60 minutes on one scale.
- **Rejected:** Recharts stacked area (default look, biggest dependency).
- **Why:** A failover shows as bars stopping in `mock` and starting in `mock-b`.

## D24. Dashboard: one live indicator

- **Choice:** One dot at the top says "Live, updated 3 s ago" or "Reconnecting". A red banner only shows when a page has no data yet. When the gateway stops answering, the keys, refusals and providers pages say after 15 s from when their numbers are.
- **Rejected:** A banner per failed section (two on the overview, both read by screen readers).
- **Why:** One place answers "is this live", and old numbers stay on screen.

## D25. Rate limits and budgets live in the gateway, not in the callers

- **Choice:** Limits belong to the gateway key and are checked in the gateway, before any provider is called.
- **Rejected:** A limiter inside Diablo and one inside Sasta Ollama, each with its own counters.
- **Why:** The provider's cost and capacity are shared, so one budget per key has to be counted in one place. A limit inside each app cannot see what the other spent and cannot stop a leaked key, and a bug in one app could switch it off.
- **Cost:** The apps have to handle a 429 and read `Retry-After`, and they depend on the gateway.

## D26. One admin key, with failed logins limited per address

- **Choice:** The dashboard and the admin API use one `ADMIN_KEY`, sent in the `X-Admin-Key` header, never in a URL, and compared in constant time. A key shorter than 32 characters turns the admin API off. Each address has 10 attempts, and one comes back every minute. A call first takes an attempt, in one step in Redis, and a right key gives it back.
- **Rejected:**
  - User accounts, OAuth or a session cookie (one person uses this, and a cookie brings CSRF and a session store; another site cannot send a header).
  - `localStorage` for the key (any script on the page can read it, and it outlives the tab). The dashboard keeps it in memory, so a reload logs me out.
  - Checking and charging in two calls (parallel wrong keys all passed the check before any was charged).
  - Letting the right key in while the address is limited (then every guess is still tested, so the limit stops nothing).
- **Why:** The real protection is the key: 32 random characters are about 190 bits, which no number of HTTP requests gets through. The limit is a second layer for a weaker key. When Redis fails I count in memory, unlike D3: a few extra attempts cost nothing, while refusing everyone would lock me out when I need the dashboard most.
- **Cost:** People behind one address share its attempts, so wrong keys from there lock the dashboard until an attempt comes back. Behind a proxy the address has to come from `X-Forwarded-For` ([DEPLOYMENT.md](DEPLOYMENT.md#dashboard-login-on-a-public-host)).

## D27. Dashboard: confirm what stops traffic, keep filters in the URL

- **Choice:** Disabling a key or a provider asks once and says what will happen; enabling does not ask. Filters and the key search live in the query string, so a reload or a shared link keeps them. The admin key never goes there.
- **Rejected:** `window.confirm` (cannot be styled or tested, and it blocks the page).
- **Why:** A mis-click on a production key stops a caller at once.

## Deployment

How a commit reaches the server is in [DEPLOYMENT.md](DEPLOYMENT.md). These are the choices behind it.

- **Build once in CI, pull by digest on the server.** CI builds the image once, scans that exact image and pushes it to ghcr.io. The server only pulls and starts it.
  - *Rejected:* Building on the server, which is what I did first. It used the server's CPU and memory while the site was serving, the bytes that ran were not the bytes that were scanned, and a rollback only worked while an old image was still on the disk.
  - *Note:* The images are public and hold no secret, so the server needs no registry login.
- **Push over ssh with a forced-command key.** GitHub Actions has a key that can only start a deploy, a rollback or a status report. The workflow run shows all of it in one place, and a leaked key can deploy only an image of my own registry path, from a commit on `origin/main`.
  - *Rejected:* A pull agent that polls for new images (one more thing to run and secure, and its result would not show in the workflow run). Kubernetes (far more machinery than two small stacks on one machine need). A personal ssh key in GitHub (it can do anything).
- **Replace in place, behind a health gate.** The new container has to be healthy and report the new version in `/v1/status`, or `deploy.sh` puts the old one back. Without the version a deploy would look green while the old container still answers.
  - *Rejected:* Two copies side by side and a switch between them. They would use the memory I keep free, and the deploy script would have to know which copy is live.
  - *Cost:* Nothing answers for a few seconds while the container is replaced. The next point covers that.
- **Caddy holds requests while the app is replaced.** When nothing answers on the app's port, Caddy keeps the request and tries to connect again every 250 ms, for up to 15 seconds (`lb_try_duration`). That is enough for the old version to finish its answers (10 s at most) and for the new one to start.
  - *Cost:* When the app is really down, a visitor waits 15 seconds for the error.
- **Caddy closes an idle connection before the app does.** The app closes a connection after 5 seconds without a request, and a POST that Caddy sent in just that moment was lost and the visitor got a 502. With `keepalive 1s` Caddy gives the connection up first.
  - *Measured:* 29 December 2026 on my laptop, 280 POSTs aimed at that moment. Before, 43 failed. After, none.
- **Caddy compresses the page files, and a browser keeps them for a year.** Only `/dashboard/assets/*`. These names contain a hash of the content, so a new version has new names and an old copy is never wrong. On the first visit the script is a third of its size (342 KB become 112 KB on 29 December 2026), and on the next it is not loaded again.
  - *Not for answers:* They are event streams, and a compressor would hold the words back.
- **One host-wide lock.** Both apps' `deploy.sh` take the same `flock` and wait up to 900 s, because they share one Caddy and one Docker daemon. Waiting is simpler than reasoning about every overlap.
- **Deploys never go backwards by accident.** A commit older than the running one is refused unless I say `--allow-older`, so a re-run of an old workflow cannot replace a newer version.
- **Deploy only from a push to this repo's `main`.** The deploy job is in `ci.yml` and needs every other job. My first version used a `workflow_run` trigger, which also matches a pull request from a fork whose branch is named `main`, so CI passing there would have deployed the fork's code to my server.
- **Backups on the server, copied to my Mac.** The alternative, a storage bucket, needs one more set of credentials on the server.
- **Free resources only, and DuckDNS.** The server is inside Oracle's free allowance. The account is on Pay As You Go to avoid capacity errors, with a quota policy and a budget alert. DuckDNS gives free host names that Let's Encrypt can issue certificates for.
- **The gateway owns Caddy and the monitoring stack.** One Caddy serves both host names, and Diablo adds its site block through the `caddy-sites/` folder.
  - *Cost:* When this repo's `Caddyfile` changes, Caddy restarts and Diablo is away for that moment too.

## The public dashboard

The site's root is open to anyone. It shows what I measured, and then a working example with simulated providers. The endpoints and their limits are in [API.md](API.md#public-no-auth).

- **Measured numbers come from files.** A script (`scripts/measured.py`) copies them out of the result files, and a test in CI compares them. A typed number gets old and nobody notices. The script names its files: with "the newest file", one run on a busy laptop would be on the front page.
- **Only example data.** Every number below them comes from the gateway key in `DEMO_KEY`, so a visitor cannot see real tokens or keys.
- **A simulated provider, zero real tokens.** `sim-a` and `sim-b` are the test mock inside the gateway, with some latency and some failures, so errors and failover appear.
- **A run looks like real traffic.** Each request belongs to one of four made-up apps, and one of them sends a burst, so a per-user limit shows up as refused requests.
- **A visitor starts it.** Loading the page does not start a run, because every crawler would spend one.
- **The last run stays.** At first all example rows went after 30 minutes, and most visitors saw an empty page. Now those of the last finished run stay. A run that a restart cuts off, or in which every request was refused, never replaces a good one.
- **One run at a time.** A visitor who presses the button during a run watches that run. Two runs at once would mix in the per-minute limits of the key and make both look wrong.
- **One answer for the whole page.** The page gets the requests of the run and adds up its figures and charts itself. With one endpoint per chart, two of them could show a different moment.
- **A limit for all visitors together.** A limit per address alone does not hold against many addresses. Both refuse when Redis cannot count.
