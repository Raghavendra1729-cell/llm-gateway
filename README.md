# LLM Gateway

**Live: https://gateway-raghav.duckdns.org**

## Try it

1. Open https://gateway-raghav.duckdns.org. A five-step tour explains the page on the first visit; "Take the tour" in the header opens it again.
2. Press **Run example traffic**. About 45 requests go through the real gateway (key check, rate limits, routing, failover, usage records) to a simulated provider, and the numbers, token charts, latency, provider lanes and request list fill in within a few seconds. It costs no AI tokens, and example rows delete themselves after 30 minutes.
3. Everything on the public page is example data. My real traffic, from the Diablo chatbot, is only on the admin pages behind **Log in as admin**.

Every model call in my projects goes through this one service. It takes OpenAI-style chat completion requests with a gateway key, checks the key, applies rate limits and a daily token budget, picks a provider for the model name, streams the answer back, and records the token usage of each request in Postgres.

![The public dashboard on the live site, 12 seconds into an example run: 27 of 45 requests sent, with totals, tokens and latency filling in](docs/images/public-live.png)

The public page on the live site during an example run (2026-12-17). The numbers are example traffic from the simulated provider.

![The first-visit tour on the public page](docs/images/public-tour.png)

The tour a visitor sees on the first visit. The admin screenshots further down are from the dashboard on my laptop on 2026-12-15, with test data. There is no automated browser test.

I wrote it because my other two projects both call a model, the credit I have is small and shared, and nothing else in front of them counted what each one spent.

- Live: https://gateway-raghav.duckdns.org on one Oracle Cloud VM, behind Caddy with a Let's Encrypt certificate. `/health`, `/ready` and `/v1/status` (https://gateway-raghav.duckdns.org/v1/status, with the running version) are open; the API needs a gateway key, the root shows the public example page (below), the admin pages at `/dashboard/admin` need the admin key, and `/metrics` answers 404 from outside.
- Diablo, the chat agent that calls it, runs on the same VM: https://diablo-raghav.duckdns.org (code: https://github.com/Raghavendra1729-cell/Diablo).

## Run it

    cp .env.example .env      # then put a random string of 32+ characters after ADMIN_KEY=
    docker compose up -d --build
    docker compose ps --format '{{.Name}} {{.Status}}'

All five containers (gateway, postgres, redis, mock, mock-b) should say `healthy` after about 40 seconds. Then:

    curl localhost:8100/health
    curl localhost:8100/v1/status

The public page is at http://localhost:8100 and the admin pages at http://localhost:8100/dashboard/admin, which ask for the `ADMIN_KEY`. For the example-traffic button, make a key with `POST /admin/keys` and put it after `DEMO_KEY=` in `.env`. Without a `.env`, or with `ADMIN_KEY` left empty, the stack still starts but every `/admin` call gets 503 `admin_disabled`, so the dashboard cannot log in.

It needs Docker with Compose and nothing else. The tests need Python 3.13 and Node 24 (what CI and the Dockerfile use), the load tests need k6, and `main` and `small` only give real answers when Sasta Ollama runs on port 8000 (its own repo) or `HF_TOKEN` is set.

Ports: gateway 8100, Postgres 5433, Redis 6380, mocks 9100 and 9101. If one is taken, `GATEWAY_PORT`, `POSTGRES_PORT`, `REDIS_PORT`, `MOCK_PORT` and `MOCK_B_PORT` change the host ports. All of them listen on 127.0.0.1 only; `GATEWAY_BIND=0.0.0.0` in `.env` opens the gateway port to other machines. `POSTGRES_PASSWORD` and `REDIS_PASSWORD` can stay empty on a laptop: Postgres then uses the password `gateway` and Redis has none. For a public host there is `docker-compose.prod.yml`, which refuses to start without both passwords and `SITE_ADDRESS`, adds Caddy for HTTPS and publishes nothing else; [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md) has the steps.

## How it ships

1. I push to `main`. CI runs the tests, the dashboard checks, shellcheck, `docker compose config`, `promtool`, `caddy validate` and a Trivy scan of the repo.
2. If everything passes, one job builds the image once on an arm64 runner (the VM is arm64), scans that exact image with Trivy and pushes it to ghcr.io.
3. A deploy job (only when the repository variable `DEPLOY_ENABLED` is `true`) connects to the VM over ssh with a key that can run one forced command, which pulls the image by digest and replaces the gateway container.
4. The VM checks health and the running version (`/v1/status` has a `version` field), and rolls back to the previous image by itself if that fails. The workflow then checks the public URL and rolls back if that fails.
5. The VM is one machine, so every deploy restarts the gateway for a few seconds: there is no blue/green and no staging.

I ran a commit that passes CI but cannot start in production through this pipeline: the VM rolled back by itself after 21 s, and a revert pushed the same way was live about 4 minutes after `git push`. The details, the failure paths and everything I ran are in [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md).

## Measured results

On my laptop (Apple M2, k6 and the whole Compose stack on the same machine, one gateway process, a mock provider that answers in 20 ms). Each number is in the file named next to it; [`docs/load-test.md`](docs/load-test.md) has the tables and what each result means.

- 2026-12-15, current code, `loadtest/results/20261215-054923.jsonl`: at 200 and at 300 requests per second every request got 200 (6,000 of 6,000 and 9,001 of 9,001). At 300 the gateway's own time was at most 1 ms at p99. At 200 the p99 through the gateway was 528 ms and its own time 29 ms at p99, which I cannot explain.
- 2026-12-15, current code, `loadtest/results/20261215-083308.jsonl` (`loadtest/run.sh "400 500" 30s`): at 400 requests per second all 12,001 requests got 200, none dropped, p50 / p99 23.5 / 43.2 ms through the gateway against 21.5 / 22.5 ms direct, `gateway_ms` p50 / p99 0 / 3 ms, 12,001 usage rows. At 500 the gateway fell behind: of 14,421 requests, 8,292 got 200, 0 got 429 and 6,129 got 503; 580 were not started; p50 / p99 322 / 13,850 ms against 21.7 / 22.4 ms direct; `gateway_ms` p50 / p99 42 / 88 ms; 8,292 usage rows for 8,292 answers. That file does not record which 503 code it was, so for that run I give no cause.
- 2026-12-15, a second 500 requests per second run, `loadtest/results/20261215-130812.jsonl`: 8,862 requests got 200, 5,454 got 503 and 684 were not started. I read `GET /admin/refusals` after it (`loadtest/results/refusals-20261215-130812.json`): all 5,454 refusals are `usage_backlog_full`, which means the usage writer fell behind. That run has the cause; the earlier 500 run above does not.
- 2026-12-14, older code: 400 requests per second was clean in one run (`loadtest/results/20261214-144436.jsonl`) and fell behind in two (`20261214-205505.jsonl`, `20261214-210028.jsonl`, p99 about 7 s). 500 was overloaded (`20261214-210028.jsonl`).
- Failure runs, 50 requests per second for 30 s, current code, `loadtest/results/failure-20261215-055137.jsonl`:
  - provider killed: 1,501 of 1,501 answered 200.
  - provider hung: 1,274 answered 200 and none failed, but 226 requests were never sent by k6 while the others waited 10 s for the hung provider.
  - Redis stopped: 521 answered 200, 724 got 429 and 256 got 503. The 503s are the gateway refusing while it is unsure whether Redis is down; the 429s are the in-memory fallback limit of 10 requests a minute.
  - Postgres stopped: 1,500 of 1,500 answered 200 because the key was still cached; an earlier run, `failure-20261214-210757.jsonl`, had 750 of 1,500 get 503 once the cached key ran out.
- Shutdown (`loadtest/results/shutdown-20261215-055528.txt`): `docker compose stop` with a stream open. The stream finished with `[DONE]` and its usage row was kept.

These are laptop numbers, not server numbers.

## How it connects to Diablo and Sasta Ollama

My other two projects both call a model: Diablo (a chat agent over my GitHub repos) and Sasta Ollama (my own small model server). Diablo calls the gateway, and the gateway calls Sasta Ollama or Hugging Face. Diablo calls the gateway at `http://localhost:8100/v1` with a `gw_` key (its `GATEWAY_URL` and `GATEWAY_KEY`). The gateway has Sasta Ollama, a local MLX server on port 8000, as the provider `sasta`. From inside Compose it reaches it at `host.docker.internal:8000`; `SASTA_URL` and `SASTA_SHARED_SECRET` in `.env` change that.

Diablo sends the alias `main` for its chat turns and `small` for one short email-cleanup call.

Hugging Face is set up as the provider `hf` but is switched off while `HF_TOKEN` is empty. `main` is hf first, then sasta; `small` is sasta first, then hf. Without a token both reach `sasta`. A request with `response_format` to `small` skips `sasta` because it is flagged as not supporting it, and gets 503 `no_provider_available` when no other provider can serve it. [`docs/OPERATIONS.md`](docs/OPERATIONS.md) has the connect steps for running all three on a laptop. On the VM, Diablo reaches the gateway through Caddy's internal listener and only the Hugging Face router is a provider; [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md#where-it-runs) has the picture.

### Switching on Hugging Face

The `hf` provider talks to the Hugging Face router (`https://router.huggingface.co/v1`, OpenAI format). It is skipped while `HF_TOKEN` is empty, and the repo has no token: `HF_TOKEN` is empty in `.env.example` and `.env` is not committed. The requests screenshot below (2026-12-15, with my own token in `.env`) shows `main` requests from Diablo's key answered by `hf` with status ok. That screenshot is the only record of real answers in the repo; no file in `loadtest/results/` covers Hugging Face, so I give no numbers for it. The automated tests never call the real service; they test the whole path against a local stand-in (`tests/integration/test_hf_path.py`): the bearer token, the model ids, streaming with usage in the last chunk, `response_format`, and the error codes.

1. Make a fine-grained token on huggingface.co with the "Make calls to Inference Providers" permission.
2. Put it in `.env`: `HF_TOKEN=hf_...`. Leave `HF_URL` empty (it is only for tests or a dedicated endpoint).
3. Restart the gateway so it reads the new env: `docker compose up -d gateway`.
4. `curl -s localhost:8100/v1/status` should now show `hf` with `"healthy": true` (before, it was `false` because the provider was unconfigured).
5. Send one request with `"model": "main"`. If `x-gateway-provider: hf` comes back, it answered. `main` is `MiniMaxAI/MiniMax-M3` and `small` falls back to `Qwen/Qwen3-Next-80B-A3B-Instruct` when Sasta is down. Both ids were on the router's public model list on 2026-12-14.

If the token is wrong (401 or 403) or the account is out of credit (402), the request still succeeds from the next provider with `x-gateway-failovers: 1`, `hf` is marked down, and `docker compose logs gateway` shows "provider rejected our credentials". Fix the token and run step 3 again. A 404 fails over and logs "provider does not know our model or url". I have not seen what the router sends for a model it does not serve; if that is a 400, it goes back to the caller as `upstream_rejected`, so check the ids against the router's model list first. A 429 fails over without counting against the breaker, and 5xx errors open the breaker after `BREAKER_FAILURES` of them.

Every `main` request goes to Hugging Face first, so it spends credit. Diablo calls `main`, so once `HF_TOKEN` is set every Diablo turn tries Hugging Face first.

## How it works

```mermaid
flowchart LR
    Diablo -->|gw_ key| GW[Gateway :8100]
    GW --> R[(Redis: limits, key cache)]
    GW --> PG[(Postgres: keys, usage)]
    GW --> S[sasta: Sasta Ollama on :8000]
    GW --> HF[hf: Hugging Face router, off without a token]
    GW --> M[mock, mock-b: tests and demos]
```

In the code a request goes route (`app/api/chat.py`) to service (`app/services/chat.py`: limits, router, proxy, usage) to client (`app/clients/provider.py`) or repository (`app/repositories/`).

- **Keys.** Each app gets a `gw_...` key. Only its sha256 is stored. A key has requests per minute, tokens per minute, a daily token budget and an optional per-user limit (the OpenAI `user` field).
- **Limits in the gateway.** I put the limits here and not in Diablo and Sasta Ollama because the provider's cost and capacity are shared: a limit inside each app cannot see what the other spent and cannot stop a leaked key, and I would need the same code twice.
- **One script for all limits.** I used token buckets checked by one Lua script in Redis because the script takes from all the buckets or none. I did not use three separate checks because a request that fails the third is already charged for the first two. So 200 requests at once against a limit of 20 let 20 through (plus one more for every 3 seconds the burst takes, which is what a token bucket refills). A 429 says which limit was hit and has a `Retry-After`.
- **Redis down or slow.** If Redis is stopped, each key gets a small in-memory limit (10 requests per minute by default), because a refused connection means nothing happened. If Redis is slow, the gateway answers 503 rather than guess, because Redis may still run my script after the timeout.
- **Routing.** Callers ask for an alias (`main`, `small`) and `providers.yaml` maps it to an ordered list of providers, so I can change providers without touching Diablo. Providers that are down, disabled, not configured or behind an open circuit breaker are skipped.
- **Failover.** If a provider fails before the first byte of the answer reaches the client, the next one is tried. After that the stream is passed through as it arrives, and a failure ends it with an error event. I did not continue on another provider at that point because the client would get mixed text from a different model.
- **Usage.** One row per request in Postgres: tokens, provider, status, timings. The rows go through a bounded queue so a slow database does not slow down answers. When the queue is full new requests get 503; I chose accounting over availability there.
- **Mock provider.** A fake OpenAI-compatible server that can add latency, stream, return errors, hang or go down on command. The tests, the load test and the failure runs all use it, so none of them calls a paid model. It has its own alias `mock`; I kept it out of `main` and `small` because a demo could look real.
- **Refused requests.** Every 429 and 503 from the limits is counted per key, reason and minute, and shown on the dashboard. I used counters and not one row per refusal because a key holder could otherwise write rows as fast as they send requests.
- **Dashboard.** A small React + TypeScript admin page with an overview, keys and their daily budget, the request log (each request has its own link, `/dashboard/admin/requests/<id>`) and provider events. The overview has one lane per provider, so a failover shows as bars moving from one lane to the next. I did not use a Recharts stacked area chart for it: it has the default look and would have been the biggest dependency.

The docs:

- [`docs/REQUIREMENTS.md`](docs/REQUIREMENTS.md): what it must do and the targets
- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md): how it works inside, and where it runs (the VM, networks, request path)
- [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md): the environment, the pipeline from `git push` to live, credentials, settings, deploying and rolling back by hand, and what I ran
- [`docs/OPERATIONS.md`](docs/OPERATIONS.md): monitoring and alerts, scans, backups and restore, logs, TLS, and what to do when something fails
- [`docs/DECISIONS.md`](docs/DECISIONS.md): the choices I made and what I gave up, including the deployment ones
- [`docs/API.md`](docs/API.md): endpoints and error codes
- [`docs/TESTING.md`](docs/TESTING.md) and [`docs/load-test.md`](docs/load-test.md): how I checked it, including the deployment tests
- [`docs/incidents.md`](docs/incidents.md): bugs I found and how I fixed them

## Monitoring

Prometheus and Grafana are in `docker-compose.monitoring.yml`, with a provisioned data source and two provisioned dashboards, "LLM gateway" and (on the VM) "Diablo". After creating `monitoring/metrics_token` (see [`docs/OPERATIONS.md`](docs/OPERATIONS.md#running-prometheus-and-grafana-on-a-laptop)), run `docker compose -f docker-compose.yml -f docker-compose.monitoring.yml up -d prometheus grafana`. Prometheus is at http://localhost:9090 and Grafana at http://localhost:3001 (user `admin`, password from `GRAFANA_ADMIN_PASSWORD` in `.env`). Both are published on 127.0.0.1 only; on the VM I reach them with an ssh tunnel.

The "LLM gateway" dashboard shows requests per second by status, the latency the gateway adds, time to first token by provider, tokens per second, refused requests, failovers, which providers are up, which breakers are open, the usage queue, Redis errors and a "Running version" panel, with a marker on the graphs when the version changes. Seven alert rules are in `monitoring/alerts.yml`; there is no Alertmanager, so they only show on the Prometheus page. [`docs/OPERATIONS.md`](docs/OPERATIONS.md#monitoring) has the metric list and the alerts.

## The admin pages

![Request log](docs/images/requests.png)
Request log filtered to provider `hf` and status ok, with the detail panel open on one request.

![Keys](docs/images/keys.png)
Keys, newest first, with their limits and today's tokens against the daily budget. I hid the key prefixes for this picture.

![Providers](docs/images/providers.png)
Providers: state, breaker, health check and recent events. `hf` has no health check, so its state comes from traffic.

![Refused requests](docs/images/refusals.png)
Refused requests per minute, key and reason, at the bottom of the requests page.

![Public page at phone width](docs/images/phone.png)
The public page at 390 pixels wide, on the live site.

## Public dashboard

The site's root (the bare domain redirects to `/dashboard/`) is a working example anyone can open without logging in. It starts empty, with a button that starts a run of 45 requests, spread over about 25 seconds, through the real gateway path (key check, limits, routing, failover, usage rows, metrics). A simulated provider answers them, so the page then fills with totals, success rate, latency percentiles, tokens by model, traffic over 24 hours or 7 days, the two simulated providers and their events, refused requests and a request list. It only reads. My real traffic, Diablo's, is visible only on the admin pages behind the admin key. The page reads `GET /public/summary`, `/public/timeseries?range=24h|7d`, `/public/providers` and `/public/requests?limit=&cursor=`, and the button calls `POST /public/demo` and then follows `GET /public/demo/{run_id}` for progress; [`docs/API.md`](docs/API.md#public-no-auth) has the fields.

Why it looks like this:

- **Only example data.** Every public number comes from the gateway key in `DEMO_KEY` (found by its hash), so a visitor cannot see real prompts, tokens or keys. Without that key every number is zero.
- **Simulated provider, zero real tokens.** The demo key uses the aliases `demo-fast`, `demo-chat` and `demo-long`, which go to `sim-a` and `sim-b`: the test mock mounted inside the gateway at `/sim`, with 150 to 900 ms of latency and about 8 % failures so errors and failover appear. `/sim` answers only callers on the same machine and gives everyone else 404.
- **A run looks like real traffic.** Each request is labelled as one of four made-up apps (`support-bot`, `search`, `summarizer`, `chat-app`) with prompts and lengths that differ per app, and `chat-app` sends a burst so a per-user limit on the demo key shows up as refused requests. The run starts in the background and the page follows its progress; nothing waits on the 25 seconds.
- **Nothing is seeded by itself.** Loading the page does not start a run, because every crawler or passer-by would otherwise spend a run and a slot of the daily cap.
- **Each run replaces the last.** The page sends the previous `run_id` with the next press, and that run's rows (and only the demo key's rows) are deleted. Anything older than 30 minutes is deleted too, at most once a minute, when the summary loads or a run starts, so cleanup has no job of its own.
- **Demo limits.** One run per address per minute and 50 runs a day, both counted in Redis, and the button refuses to run when Redis cannot be read. Without `DEMO_KEY` it answers 503 `demo_disabled`.
- **Nothing sensitive is stored.** The gateway never saves prompts or answers, only counts and timings. Rows show the key as `demo`; there are no IP addresses, no request ids (the client request id is chosen by the caller) and no provider event `detail`, which can hold upstream error text.
- **Answers are cached in memory for 20 seconds (10 for the request list), or 2 seconds while a run is going.** The VM has 2 CPUs and the page is open to everyone, so many visitors share one query per endpoint.
- **The request list goes back 500 rows and no further**, and the longest chart range is 7 days, so no reader can walk the whole table.
- **No new index.** Every public query filters on the demo key, and the existing indexes cover that: on my local copy with 260,000 rows, the all-time count used `usage_records_key_created` (0.9 ms) and the 24-hour query used `usage_records_created` (0.1 ms), checked with `EXPLAIN ANALYZE`. The paged list uses the primary key.
- **Postgres down gives a 503** (`stats_unavailable`) instead of old or made-up numbers.

## Use it

Make a key (`-T` keeps a terminal from adding a carriage return to the key) and send one request. This went to Sasta Ollama through the alias `main`, because `hf` had no token at the time:

    $ KEY=$(docker compose exec -T gateway python -m scripts.seed_key --name demo --rpm 60 --tpm 20000 --daily 300000 --user-rpm 3)
    $ curl -s -i localhost:8100/v1/chat/completions -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" \
        -d '{"model": "main", "max_tokens": 20, "messages": [{"role": "user", "content": "Say hi in three words."}]}'
    HTTP/1.1 200 OK
    date: Tue, 15 Dec 2026 00:33:08 GMT
    server: uvicorn
    x-gateway-provider: sasta
    x-gateway-failovers: 0
    x-gateway-request-id: gw_04ab1c2c998d40208ac084380b410631
    x-ratelimit-remaining-requests: 59
    x-ratelimit-remaining-tokens: 20000
    content-length: 310
    content-type: application/json
    x-request-id: req_15460329717a

    {"id":"chatcmpl-d6dc5f7dc4f84c079e8e13b6","object":"chat.completion","created":1797294789,"model":"mlx-community/Qwen2.5-3B-Instruct-4bit","choices":[{"index":0,"message":{"role":"assistant","content":"Hello there"},"finish_reason":"stop"}],"usage":{"prompt_tokens":35,"completion_tokens":2,"total_tokens":37}}

The key is only shown once, so `$KEY` is a shell variable and is not written to any file. If Sasta Ollama is not running, the same request gets 503 `no_provider_available`. The alias `mock` goes to the two mock providers and is what I use below so nothing calls a model.

More things to try (output from my laptop on 2026-12-15; load `ADMIN_KEY` into the shell first with `set -a; . ./.env; set +a`; ids and times differ on every run). The list also shows older refusals from earlier runs, I show only the new row:

Send a request to the mock and read the gateway headers (which provider answered, how many failovers, what is left of the limits):

    $ curl -s -i localhost:8100/v1/chat/completions -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" \
        -d '{"model": "mock", "max_tokens": 5, "messages": [{"role": "user", "content": "hi"}]}'
    HTTP/1.1 200 OK
    x-gateway-provider: mock
    x-gateway-failovers: 0
    x-gateway-request-id: gw_c84c746dc1a040818a1c239d8068499e
    x-ratelimit-remaining-requests: 59
    x-ratelimit-remaining-tokens: 19995
    x-request-id: req_1b5f6f5d1bd6
    ...
    {"id":"mock-0b54c7c449134c51a86a8f7e6b751edf","object":"chat.completion",...,"usage":{"prompt_tokens":1,"completion_tokens":5,"total_tokens":6}}

Trip the per-user limit. The fourth request from `visitor-1` in a minute gets a 429 that says which limit it hit and when to come back:

    $ for i in 1 2 3 4; do curl -s -o /dev/null -D - localhost:8100/v1/chat/completions -H "Authorization: Bearer $KEY" \
        -H "Content-Type: application/json" \
        -d '{"model": "mock", "max_tokens": 5, "user": "visitor-1", "messages": [{"role": "user", "content": "hi"}]}' \
        | grep -iE "^HTTP|retry-after"; done
    HTTP/1.1 200 OK
    HTTP/1.1 200 OK
    HTTP/1.1 200 OK
    HTTP/1.1 429 Too Many Requests
    retry-after: 20
    $ curl -s localhost:8100/v1/chat/completions ... (same request again)
    {"error":{"message":"request rate limit reached for this user","type":"rate_limit","code":"user_rate_limit_exceeded"}}

The two refused requests write no usage row, but they are counted per minute. After the next flush (5 s):

    $ curl -s "localhost:8100/admin/refusals?status=user_rate_limited" -H "X-Admin-Key: $ADMIN_KEY"
    {"data":[{"minute":"2026-12-15T00:28:00Z","key_id":"5ae2243b-...","status":"user_rate_limited","count":2}]}

Stop the first provider. The next request fails over to `mock-b` before any byte reaches the client. Once the health check has marked `mock` down, requests skip it and there is no failover left to count:

    $ docker compose stop mock
    $ curl ... -d '{"model": "mock", ...}' | grep -iE "^HTTP|x-gateway-(provider|failovers)"
    HTTP/1.1 200 OK
    x-gateway-provider: mock-b
    x-gateway-failovers: 1
    $ curl -s localhost:8100/v1/status          # about 10 seconds later
    {"providers":[{"name":"sasta","healthy":true,...},{"name":"hf","healthy":false,"last_seen":null},
                  {"name":"mock","healthy":false,"last_seen":"2026-12-15T00:28:45.381338Z"},{"name":"mock-b","healthy":true,...}]}
    $ curl ... | grep -iE "^HTTP|x-gateway-(provider|failovers)"
    HTTP/1.1 200 OK
    x-gateway-provider: mock-b
    x-gateway-failovers: 0
    $ docker compose start mock                 # healthy again on the next check

The status is only as fresh as the health check: with the default 5 s interval a dead provider can still show `healthy: true` for about 10 s (up to about 14 s if it hangs rather than refuses). See [`docs/API.md`](docs/API.md).

Then open http://localhost:8100/dashboard/admin, log in with `ADMIN_KEY`, and the requests above are on the overview, the keys page and the request log, the two refusals are in the Refused figure and the refused requests table, and `mock` is back to up on the providers page.

## Tests

    docker compose up -d postgres redis
    python3.13 -m venv .venv && source .venv/bin/activate && pip install -r requirements-dev.txt
    pytest -q
    cd admin-ui && npm ci && npm run lint && npm run typecheck && npx vitest run && npm run build

The integration tests start the gateway and mock providers inside the test process and use their own database, so run one pytest session at a time. Both suites passed on 2026-12-15. [`docs/TESTING.md`](docs/TESTING.md) lists what each kind of test proves and how to run the slow ones.

## Limits

- One VM: every deploy restarts the gateway container, so requests fail for a few seconds. No blue/green, no canary, no staging environment.
- Pull requests and branch protection are not enforced. I push to `main` on a solo repo; CI still gates the image and the deploy.
- No Alertmanager: alerts show on the Prometheus page only. Database backups are on the same VM unless I copy them off by hand.
- The container images on ghcr.io are public. Whether Oracle reclaims an almost idle instance on a Pay As You Go account is not verified.
- Sasta Ollama runs only on my Mac and is not deployed; on the VM the Hugging Face router is the only provider.
- Diablo's gateway key has no per-visitor limit yet on the VM.
- No automated test calls the real Hugging Face router. The tests use a local stand-in; the only record of real answers is the requests screenshot above and one question through the live site.
- Health and breaker state live in each gateway process, so several copies would each keep their own.
- No limit on how many streams one key can keep open at once.
- Token counts are estimated from characters when a provider does not report usage.
- Usage rows still in memory are lost if the process is killed.
- There is no automated browser test of the dashboard. It has unit tests and a build check only.
- Nothing in the repo tests `scripts/deploy.sh` or `ops/vm-deploy` automatically; I checked them with shellcheck, bad-input tests and real runs on the VM ([`docs/TESTING.md`](docs/TESTING.md#deployment-tests)).
