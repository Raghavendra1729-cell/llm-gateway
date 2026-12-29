# Decisions

Each entry says what I chose, what I rejected, why, and what it costs. How the parts behave step by step is in [ARCHITECTURE.md](ARCHITECTURE.md).

## D1. Token buckets in one Lua script

- **Choice:** Each key has a token bucket for requests and one for tokens, plus a daily budget. One Lua script in Redis checks them together and takes from all or from none.
- **Rejected:** A fixed window (twice the limit gets through at its edge), a sliding window log (memory grows with traffic), three separate checks (a request that fails the third was already charged for the first two).
- **Why:** A bucket is two numbers per key, it allows short bursts, and a request can cost more than 1.
- **Cost:** A full bucket plus a minute of refill lets up to about twice the limit through in the first minute.

## D2. Reserve tokens, then settle

- **Choice:** Before the call I reserve an estimate of the tokens, and after it I correct that to the real usage. If the client sends no `max_tokens`, the provider gets the default that I reserved (`DEFAULT_MAX_TOKENS`).
- **Rejected:** Charging after the answer (100 parallel requests would all start before the first one is charged).
- **Why:** The real count is only known at the end, and this way the provider cannot produce more than I reserved.
- **Cost:** Until the answer is there, a large `max_tokens` holds more of the limit than it needs. A low estimate can push the bucket below zero, and the key then waits longer.

## D3. Redis down or slow: fall back only when it refused

- **Choice:** If Redis refuses the connection, buckets in the gateway's own memory take over. After any other error, such as a timeout, the gateway answers 503 for a few seconds ([drawing](ARCHITECTURE.md#when-redis-refuses-or-hangs)).
- **Rejected:** Falling back on every error (a paused Redis later ran the waiting scripts, and more than the limit passed). Refusing everything (Diablo would go down because of a cache server).
- **Why:** A refused connection means that nothing happened. After a timeout Redis may still run my script, and I would rather refuse than break the limit.
- **Cost:** The fallback does not check the daily budget, and its buckets are per process.

## D4. Daily budget rebuilt lazily from Postgres

- **Choice:** If the budget counter is missing in Redis, the limiter fills it from today's rows in `usage_records` and checks again.
- **Rejected:** A job at startup (Redis can lose its data later too).
- **Why:** It covers every way the counter can go missing, also the start of a new day.
- **Cost:** The first request of a key each day needs Postgres. When that cannot be read, the answer is 503 `budget_unavailable`.

## D5. Per-user limit inside a key

- **Choice:** A key can have a limit per user (`user_rpm_limit`), checked in the same script, for requests that carry the OpenAI `user` field.
- **Rejected:** Limiting inside Diablo (limits would live in two places) or by client IP (the gateway only sees Diablo's).
- **Why:** Without it one noisy visitor uses up the whole key.
- **Cost:** The gateway has to believe the user id that the caller sends. The key's own limits still hold.

## D6. Key cache in Redis with HMAC names and a revoke tombstone

- **Choice:** A key record is cached for 60 s, under a name made from the key's hash and a secret (an HMAC with `KEY_CACHE_SECRET`). Turning a key off writes a `revoked` marker in its place, and a lookup only writes where nothing is (`SET NX`).
- **Rejected:** Plain sha256 names (someone who can write to Redis could plant a record for a key they made up). Just deleting the record (a lookup at the same moment could bring the active one back). No cache (every request would need Postgres).
- **Why:** Revoking a leaked key has to work at once.
- **Cost:** If Redis is down when I change a key, the admin call answers 503 `cache_unavailable`: Postgres has the change, but an old record may still be in the cache.

## D7. Health checks and a count-based breaker

- **Choice:** Ping each health URL every 5 s and skip a provider after two failures. Separately, a breaker opens after 5 real failures in 30 s.
- **Rejected:** Only pings (a provider can answer `/health` and fail real calls). Only a breaker (when my Mac sleeps, the first requests pay for it).
- **Why:** The ping finds "the Mac is off" early, and the breaker finds what the ping misses.
- **Cost:** The state is per process and starts as unknown, which routing treats as up.

## D8. What counts against the breaker

- **Choice:** Only faults of the provider: connection errors, timeouts, 5xx, empty or broken answers, a stream cut in the middle. A 429 or another 4xx moves the request to the next provider without counting.
- **Rejected:** Counting every answer that is not a 2xx.
- **Why:** All keys share the breaker, so one caller with bad requests could take the provider from everyone ([a case I found](incidents.md#a-bad-number-in-one-request-opened-the-breaker-for-everyone)).
- **Cost:** A provider that only says 429 is still asked first by every request.

## D9. Credential errors keep a provider down

- **Choice:** A 401, 402 or 403 marks the provider down until I enable it in the admin API or restart.
- **Rejected:** Letting a good ping clear it (pings carry no credential, so the provider would go down and up every few seconds).
- **Why:** It is a wrong token or an empty account, and trying again changes nothing.
- **Cost:** I have to enable the provider by hand.

## D10. Provider capabilities and request-based skipping

- **Choice:** The providers file says which providers support `response_format` and `tools`, and routing skips one that lacks what the request uses. If none has it, the caller gets a 400 that names it.
- **Rejected:** Removing the fields (the caller asked for JSON and would get plain text). Sending them anyway (a wasted call every time).
- **Why:** The failure is known in advance.
- **Cost:** I have to keep that list right by hand.

## D11. No retry after the stream started

- **Choice:** When a stream breaks in the middle, I send an error event and `[DONE]`, and record the partial usage.
- **Rejected:** Going on with another provider (one answer with text from two models).
- **Why:** Failover is only safe while the client has seen nothing.
- **Cost:** The client has half an answer and has to ask again.

## D11b. A connection pool per provider

- **Choice:** Every provider address has its own 500 connections. A request that gets none within 1 second goes to the next provider, or gets a 503 when there is none.
- **Rejected:** One shared pool, which is what I had. A provider that hung took every connection, also those the healthy one needed ([incidents.md](incidents.md#a-hung-provider-also-took-down-the-healthy-one-behind-it)).
- **Why:** A provider that hangs can only block itself. A full pool is my own limit, so it never counts against the breaker.
- **Cost:** The gateway can hold more connections in total. `USAGE_BUFFER_MAX` (1000) limits all requests in flight together.

## D12. A client that leaves is cancelled upstream, but still pays

- **Choice:** On disconnect I cancel the provider call. A stream pays for what was sent. If nothing had reached the client yet, the key pays the whole reservation. Only a request that never reached a provider is refunded.
- **Rejected:** Refunding everything (hang up each time and never use up a limit).
- **Why:** The provider may already be spending tokens.
- **Cost:** A client that leaves early can pay for more than was produced.

## D13. One usage row per request

- **Choice:** The gateway makes its own id for each request, and a second row with the same id is ignored. The client's `X-Request-Id` goes in a separate column.
- **Rejected:** The client's id as the unique key (a client that repeats an id would lose a row).
- **Why:** A failover belongs to one request, so it is one row.
- **Cost:** The row names only the last provider, and how many failed before it.

## D14. Usage queue as back-pressure

- **Choice:** Before the call a request reserves a place in a queue in memory (`USAGE_BUFFER_MAX`, 1000), and its row takes that place at the end. A background task writes the rows in batches. When every place is taken, a new request gets 503 `usage_backlog_full`.
- **Rejected:** Writing inside the request (fails when Postgres is down). Only checking whether the queue is full (688 rows lost in one overload run, [incidents.md](incidents.md#usage-rows-lost-when-the-gateway-was-overloaded)).
- **Why:** I would rather refuse a request than answer it without counting it.
- **Cost:** The queue also limits the requests in flight, and a crash loses the rows that are still in memory.

## D15. Refused requests are counters, not rows

- **Choice:** `refused_requests` has one counter per minute, key and reason. The gateway counts in memory and writes every 5 s.
- **Rejected:** One row per refusal.
- **Why:** A key holder could write rows as fast as they send requests.
- **Cost:** I cannot look up a single refused request.

## D16. Graceful shutdown

- **Choice:** At a stop, open streams get 10 s and are then cancelled. The gateway then writes the usage queue and the counters. Docker kills it only after 30 s.
- **Rejected:** The defaults: uvicorn waits for every stream to end and Docker kills after 10 s, so a long stream was killed before its row was written.
- **Why:** A normal restart should lose no accounting.
- **Cost:** A restart cuts a stream that needs longer than 10 s.

## D17. One cleanup path

- **Choice:** `Call.close` ends every request, however it ended: it writes the row and settles the limits, or gives the place back. The middleware runs it in a `finally`. Only an answer without streaming is settled a moment earlier, because its headers say what is left of the limit.
- **Rejected:** Cleanup in the streaming response or in a background task (a request cancelled before the response started kept its place in the queue).
- **Why:** There is one place to look at.

## D18. Aliases: main, small, mock

- **Choice:** Clients ask for an alias, and the providers file says what stands behind it. On my laptop (`providers.yaml`) `main` is Hugging Face then Sasta Ollama, `small` is the other way round, and `mock` is for tests. On the server (`providers.prod.yaml`) `main` and `small` go to Hugging Face only.
- **Rejected:** The mock inside `main` or `small` (a demo could look real).
- **Why:** I can change providers without touching Diablo.
- **Cost:** On the server there is no second provider for real requests, so when Hugging Face fails the caller gets the error.

## D19. I removed the response cache

- **Choice:** No cache of answers. I had one and took it out.
- **Why:** Diablo asks at a temperature above 0, so it never hit. It also stored answer text in Redis, against D20.
- **Cost:** The same question costs tokens again.

## D20. What is logged and stored

- **Choice:** Sizes, ids, times, status and the first characters of the key. No prompt or answer text, ever.
- **Why:** Diablo's visitors type free text, and I do not want it in a second system.
- **Cost:** I cannot read later what a failed request asked.

## D21. Public endpoints

- **Choice:** `/v1/status` is open. It shows the running version and, per provider, only name, healthy, state and last seen. `/metrics` needs a token when `METRICS_TOKEN` is set.
- **Rejected:** Always closing `/metrics` (on a laptop Prometheus and the tests read it without a token).
- **Why:** Neither of them shows a key or a user.
- **Cost:** I must not forget the token on a public host. Without it the gateway logs a warning, and Caddy answers 404 for `/metrics` in any case.

## D22. Stack

- **Choice:** Python 3.13 and FastAPI, asyncpg with hand-written SQL and numbered migrations, one VM with Compose, a real mock provider, k6 for load.
- **Rejected:** Go (I would have had to learn it first), an ORM and Alembic (there are five tables), Kubernetes (made for many servers, I have one), a load tool in Python (it could be the bottleneck).
- **Why:** The smallest set that does the job.
- **Cost:** It is one process, so one CPU core is the limit ([load-test.md](load-test.md#load-15-december-2026)). The breaker, the health state, the fallback buckets and the usage queue are per process.

## D23. Dashboard: provider lanes instead of a chart

- **Choice:** One row per provider: its state, and 60 small bars for the last 60 minutes on one scale.
- **Rejected:** A stacked area chart from Recharts (a large dependency for one chart).
- **Why:** A failover shows as bars stopping in one row and starting in the next.

## D24. Dashboard: one live indicator

- **Choice:** One dot at the top says "Live" or "Reconnecting". Old numbers stay on screen, and after 15 s a note says from when they are.
- **Rejected:** A banner for each failed part of the page (two at once on the overview).
- **Why:** One place answers "is this live".

## D25. Rate limits and budgets live in the gateway, not in the callers

- **Choice:** Limits belong to the gateway key and are checked in the gateway, before any provider is called.
- **Rejected:** A limiter inside each app, with its own counters.
- **Why:** The apps share one credit, so it has to be counted in one place. A limit inside one app cannot see what the others spent, and cannot stop a leaked key.
- **Cost:** The apps have to handle a 429, and they depend on the gateway.

## D26. One admin key, with failed logins limited per address

- **Choice:** The dashboard and the admin API use one `ADMIN_KEY` of at least 32 characters, sent in a header, never in a URL, and compared in constant time. Each address has 10 attempts, and one comes back every minute. A call first takes an attempt, in one step in Redis, and a right key gives it back.
- **Rejected:** User accounts or a session cookie (one person uses this, and a cookie brings CSRF and a session store). `localStorage` for the key (any script on the page could read it, so now a reload logs me out). Checking first and charging later (parallel wrong keys all passed the check). Letting the right key in while the address is limited (then every guess is still tested, and the limit stops nothing).
- **Why:** The real protection is the key: 32 random characters are about 190 bits, which nobody guesses over HTTP. The limit is a second layer for a weaker key. When Redis fails I count in memory, because refusing everyone would lock me out when I need the dashboard most.
- **Cost:** People behind one address share its attempts, so wrong keys from there lock the dashboard until one comes back.

## D27. Dashboard: confirm what stops traffic, keep filters in the URL

- **Choice:** Disabling a key or a provider asks once and says what will happen. Enabling does not ask. Filters are in the URL, so a reload or a shared link keeps them. The admin key never goes there.
- **Rejected:** `window.confirm` (cannot be styled or tested).
- **Why:** A mis-click on a production key stops a caller at once.

## Deployment

How a commit reaches the server is in [DEPLOYMENT.md](DEPLOYMENT.md). These are the choices behind it.

- **Build once in CI, pull by digest on the server.** CI builds the image, scans exactly that image and pushes it to ghcr.io. The server only pulls and starts it.
  - *Rejected:* Building on the server, which is what I did first. It took CPU and memory from the running site, and what ran was not what had been scanned.
  - *Cost:* The images are public, so nothing secret may be in them.
- **Push over ssh with a key that can do one thing.** GitHub Actions has a key that can only start a deploy, a rollback or a status report. If it leaks, it can deploy only an image of my own registry path, from a commit on `origin/main`.
  - *Rejected:* A program on the server that looks for new images (one more thing to run, and its result would not show in the workflow run). Kubernetes (far more than two small apps on one machine need). My personal ssh key in GitHub (it can do anything).
- **Replace in place, behind a health gate.** The new container has to be healthy and report the new version, or `deploy.sh` puts the old one back.
  - *Rejected:* Two copies side by side and a switch between them. They need more memory, and a script that knows which copy is live.
  - *Cost:* Nothing answers for a few seconds while the container is replaced. The next point covers that.
- **Caddy holds requests while the app is replaced.** It keeps a request and tries to connect again every 250 ms, for up to 15 seconds. That is enough for the new version to start. When a long answer is running, the old version finishes it first, for up to 10 seconds. On my server that and the start together can be more than 15, so then a few requests can still fail.
  - *Cost:* When the app is really down, a visitor waits 15 seconds for the error.
- **Caddy closes an idle connection before the app does** (`keepalive 1s`). The app closes one after 5 seconds. A POST that Caddy sent in just that moment was lost, and the visitor got a 502.
  - *Measured:* 29 December 2026 on my laptop, 280 POSTs aimed at that moment. Before, 43 failed. After, none.
- **Caddy compresses the page files, and a browser keeps them for a year.** Their names contain a hash of the content, so an old copy is never wrong. The script is a third of its size on the first visit (342 KB become 112 KB on 29 December 2026) and is not loaded again on the next. Answers are not compressed, because that would hold back the words of a stream.
- **One lock for both apps.** Both `deploy.sh` take the same `flock` and wait up to 900 s, because they share one Caddy and one Docker.
- **No deploy goes backwards by accident.** A commit older than the running one is refused unless I say `--allow-older`, so a re-run of an old workflow cannot replace a newer version.
- **Deploy only from a push to this repo's `main`.** The deploy job is in `ci.yml` and needs every other job. My first version used a `workflow_run` trigger, which also matches a pull request from a fork whose branch is named `main`, so it would have deployed the fork's code to my server.
- **Backups on the server, copied to my Mac.** A storage bucket would need one more set of credentials on the server.
- **Free resources only.** The server is inside Oracle's free allowance. The account is on Pay As You Go to avoid capacity errors, with a quota policy and a budget alert. DuckDNS gives free host names that Let's Encrypt can issue certificates for.
- **The gateway owns Caddy and the monitoring stack.** One Caddy serves both host names, and Diablo adds its site block through the `caddy-sites/` folder.
  - *Cost:* When this repo's `Caddyfile` changes, Caddy restarts and Diablo is away for that moment too.

## The public dashboard

The site's root is open to anyone. It shows what I measured, and then a working example with simulated providers. The endpoints and their limits are in [API.md](API.md#public-no-auth).

- **Measured numbers come from files.** `scripts/measured.py` copies them out of the result files, and a test compares them, because a typed number gets old and nobody notices. The script names its files: with "the newest file", one run on a busy laptop would be on the front page.
- **Only example data.** The example uses one gateway key (`DEMO_KEY`) and two simulated providers inside the gateway, with some latency and some failures. So it costs no tokens, and no real traffic can show up.
- **A run looks like real traffic.** Its requests belong to four made-up apps, and one of them sends a burst, so refused requests show up too.
- **A visitor starts it.** If loading the page did, every crawler would start a run.
- **The last run stays.** At first all example rows went after 30 minutes, and most visitors saw an empty page. A run that is cut off or refused completely never replaces a good one.
- **One run at a time.** A visitor who presses the button during a run watches that run. Two at once would mix in the per-minute limits.
- **One answer for the whole page.** With one endpoint per chart, two charts could show a different moment.
- **A limit for all visitors together,** because a limit per address alone does not hold against many addresses.
