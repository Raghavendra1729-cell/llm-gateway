# LLM Gateway

**Live: https://gateway-raghav.duckdns.org**

Every model call in my projects goes through this one service. It takes OpenAI-style chat completion requests with a gateway key, checks the key, applies rate limits and a daily token budget, picks a provider for the model name, fails over to the next provider when one is down, streams the answer back, and records the token usage of each request in Postgres. I wrote it because my other two projects both call a model, the credit I have is small and shared, and nothing else in front of them counted what each one spent.

It runs on one Oracle Cloud Always Free VM behind Caddy, next to [Diablo](https://github.com/Raghavendra1729-cell/Diablo), the chat agent that calls it (https://diablo-raghav.duckdns.org). A push to `main` goes through CI, one image build, a scan, and a deploy by digest that rolls itself back when the new version is not healthy.

**Live metrics:** https://gateway-raghav.duckdns.org/grafana, one read-only Grafana dashboard of the server and the apps on it. How it is kept to that one page is in [docs/OBSERVABILITY.md](docs/OBSERVABILITY.md#the-public-overview).

**Try it:** open the live link and send one request. The page shows the path it took (key, route, limits, provider, answer), where it stopped if it was refused, and exactly what a caller gets back. The other buttons break a provider, ask for a wrong model or use a wrong key. **Run example traffic** sends 45 requests and fills in the numbers: failovers, refusals, tokens, and how much of the time was the gateway and how much was the provider. A part about the limits says what is limited and what a limited caller gets. The requests go through the real gateway path (key check, rate limits, routing, failover, usage records) to a simulated provider, so they cost no AI tokens, and the rows are deleted after 30 minutes. Everything on the public page is example data. My real traffic is only on the admin pages behind the admin key.

![The public dashboard on the live site, 12 seconds into an example run: 27 of 45 requests sent, with totals, tokens and latency filling in](docs/images/public-live.png)

The public page on the live site during an example run (2026-12-17).

## How it works

```mermaid
flowchart LR
    C[Caller: Diablo, curl, any OpenAI client] -->|gw_ key| GW[Gateway]
    GW --> R[(Redis: rate limits, key cache)]
    GW --> PG[(Postgres: keys, usage rows)]
    GW --> P1[Provider 1: Hugging Face router]
    GW -.->|failover| P2[Provider 2: Sasta Ollama or a mock]
    PR[Prometheus, Grafana, Alertmanager] -->|scrapes metrics| GW
```

A request goes route (`app/api/`) to service (`app/services/`: auth, limits, router, proxy, usage) to client (`app/clients/`) or repository (`app/repositories/`). [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) has the request path step by step and the picture of the VM.

The decisions that shaped it, one line each. The reasons and what I gave up are in [`docs/DECISIONS.md`](docs/DECISIONS.md).

- **Limits live in the gateway, not in each app**, because the provider's cost is shared and a limit inside one app cannot see what the other spent ([D25](docs/DECISIONS.md#d25-rate-limits-and-budgets-live-in-the-gateway-not-in-the-callers)).
- **All limits are token buckets checked by one Lua script in Redis**, so a request takes from every bucket or from none ([D1](docs/DECISIONS.md#d1-token-buckets-in-one-lua-script)).
- **Redis refused means a small in-memory limit, Redis slow means 503**, because after a timeout the script may still run ([D3](docs/DECISIONS.md#d3-redis-down-or-slow-fall-back-only-when-it-refused)).
- **Callers ask for an alias (`main`, `small`), not a provider**, so I can change providers without touching the callers ([D18](docs/DECISIONS.md#d18-aliases-main-small-mock)).
- **Failover only before the first byte reaches the client.** After that a second provider would mix text from two models ([D11](docs/DECISIONS.md#d11-no-retry-after-the-stream-started)).
- **Health checks plus a circuit breaker per provider**, so a failing provider is skipped instead of tried on every request ([D7](docs/DECISIONS.md#d7-health-checks-and-a-count-based-breaker)).
- **One usage row per request through a bounded queue.** A slow database does not slow answers, and when the queue is full new requests get 503: I chose accounting over availability ([D14](docs/DECISIONS.md#d14-usage-queue-as-back-pressure)).
- **Refused requests are counters, not rows**, so a key holder cannot write rows as fast as they send requests ([D15](docs/DECISIONS.md#d15-refused-requests-are-counters-not-rows)).
- **Only the sha256 of a key is stored, and prompts and answers are never stored** ([D6](docs/DECISIONS.md#d6-key-cache-in-redis-with-hmac-names-and-a-revoke-tombstone), [D20](docs/DECISIONS.md#d20-what-is-logged-and-stored)).
- **The public page shows only example traffic from a simulated provider** ([the public dashboard](docs/DECISIONS.md#the-public-dashboard)).
- **Build the image once, deploy it by digest, roll back by itself** ([Deployment](docs/DECISIONS.md#deployment)).

## Run it

    cp .env.example .env      # then put a random string of 32+ characters after ADMIN_KEY=
    docker compose up -d --build
    docker compose ps --format '{{.Name}} {{.Status}}'

All five containers (gateway, postgres, redis, mock, mock-b) should say `healthy` after about 40 seconds. Then:

    KEY=$(docker compose exec -T gateway python -m scripts.seed_key --name me --rpm 60 --tpm 20000 --daily 300000)
    curl localhost:8100/v1/chat/completions -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" \
      -d '{"model": "mock", "messages": [{"role": "user", "content": "hi"}]}'

Any OpenAI client works the same way, only the address, the key and the model name change:

    from openai import OpenAI
    client = OpenAI(base_url="http://localhost:8100/v1", api_key="gw_...")
    print(client.chat.completions.create(model="mock", messages=[{"role": "user", "content": "hi"}]))

The public page is at http://localhost:8100 and the admin pages at http://localhost:8100/dashboard/admin, which ask for the `ADMIN_KEY`. It needs Docker with Compose and nothing else. The alias `mock` goes to two fake providers, so nothing calls a paid model. [`docs/API.md`](docs/API.md#a-walk-through-it-on-a-laptop) walks through making a key, hitting a rate limit and watching a failover, with the real output. Host ports and the other settings are in `.env.example`, and connecting it to Diablo, Sasta Ollama or Hugging Face is in [`docs/OPERATIONS.md`](docs/OPERATIONS.md#running-it-on-a-laptop-and-connected-to-the-other-projects).

Tests (Python 3.13 and Node 24, what CI and the Dockerfile use):

    docker compose up -d postgres redis
    python3.13 -m venv .venv && source .venv/bin/activate && pip install -r requirements-dev.txt
    pytest -q
    cd admin-ui && npm ci && npm run lint && npm run typecheck && npx vitest run && npm run build

CI runs both suites on every push. [`docs/TESTING.md`](docs/TESTING.md) lists what each test file proves.

## How it ships

1. I push to `main`. CI runs the tests, the dashboard checks, shellcheck, actionlint, tests of the deploy scripts against a fake `docker`, `docker compose config`, `promtool` (config, rules and rule unit tests), `amtool`, `caddy validate` and a Trivy scan of the repo.
2. If everything passes, one job builds the image once on an arm64 runner (the VM is arm64), starts it once to import the app, scans that exact image with Trivy and pushes it to ghcr.io.
3. A deploy job connects to the VM over ssh with a key that can run one forced command, which pulls the image by digest and replaces the gateway container.
4. The VM checks health and the running version (`/v1/status` has a `version` field), and rolls back to the previous image by itself if that fails. The workflow then checks the public URL and rolls back if that fails.
5. The VM is one machine, so every deploy restarts the gateway for a few seconds: there is no blue/green and no staging.

I ran a commit that passes CI but cannot start in production through this pipeline: the VM rolled back by itself after 21 s, and a revert pushed the same way was live about 4 minutes after `git push`. The details, the failure paths and everything I ran are in [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md).

**Monitoring.** Prometheus scrapes the gateway, the host (node_exporter), every container (cAdvisor), Postgres, Redis, Caddy and a probe of the two public URLs. Alert rules cover the app, disk, memory, restarts, the database, the sites, certificates and stale backups, and have unit tests in CI. Grafana has three dashboards from files in this repo. Nothing of it is reachable from the internet, and no alert is sent outside the VM because Alertmanager has no receiver switched on. [`docs/OBSERVABILITY.md`](docs/OBSERVABILITY.md) has what is measured and why, every alert, and what is not monitored.

## Measured results

On my laptop (Apple M2, k6 and the whole Compose stack on the same machine, one gateway process, a mock provider that answers in 20 ms). These are laptop numbers, not server numbers. [`docs/load-test.md`](docs/load-test.md) has every run, the file each number comes from, and the ones I cannot explain.

- At 400 requests per second all 12,001 requests got 200, with p50 / p99 of 23.5 / 43.2 ms through the gateway against 21.5 / 22.5 ms direct.
- At 500 the gateway fell behind: in the run where I recorded the cause, 8,862 requests got 200 and 5,454 got 503, all of them `usage_backlog_full`, which is the usage queue refusing new work.
- On 2026-12-26 I moved the server from pure Python libraries to uvloop, httptools and hiredis. Compared side by side, old and new and new and old again, a request at 400 per second costs about 15% less CPU (1.55 instead of 1.8 ms).
- First provider hangs during 100 requests per second: with one connection pool per provider the median stayed at 25 ms, before it was 2.6 s. The requests already waiting on the hung provider still wait out its 10 s timeout.
- Provider killed during 50 requests per second: 1,501 of 1,501 answered 200.
- Redis stopped: 521 answered 200, 724 got 429 from the in-memory fallback limit and 256 got 503 while the gateway was unsure whether Redis was down.
- `docker compose stop` with a stream open: the stream finished with `[DONE]` and its usage row was kept.

## Where things are

```
app/                the gateway
  api/              routes: chat, admin, public, system (health, status, metrics)
  services/         auth, limiter (+ Lua scripts), router, proxy, breaker, health, usage, metrics, demo
  clients/          Postgres pool, Redis, the HTTP client for providers
  repositories/     the SQL queries
  schemas/          request models
  db/migrations/    numbered .sql files, applied at startup
admin-ui/           React + TypeScript: the public page and the admin pages
mock_provider/      fake OpenAI-compatible provider for tests, load tests and the public demo
tests/              unit/, integration/ (real Postgres and Redis), deploy/ (deploy scripts against a fake docker)
loadtest/           k6 scripts and the saved results
scripts/            deploy.sh, backup.sh, pull-backups.sh, restore-test.sh, vm-setup.sh, seed_key.py
ops/                vm-deploy (the only command the deploy key can run), crontab.example
monitoring/         prometheus.yml, rules/ (+ tests/), targets/, targets.prod/, alertmanager/, blackbox.yml, grafana/
docker-compose.yml             local stack
docker-compose.prod.yml        on top of it for the VM: Caddy, pinned versions, no published ports
docker-compose.monitoring*.yml Prometheus, Grafana, Loki, Alloy, Alertmanager and the exporters
providers.yaml, providers.prod.yaml   providers and aliases, local and on the VM
Caddyfile           HTTPS, security headers, /metrics closed to the outside
.github/workflows/  ci.yml, deploy.yml, security-scan.yml (weekly), uptime.yml (every 30 minutes)
```

The docs:

- [`docs/REQUIREMENTS.md`](docs/REQUIREMENTS.md): what it must do and the targets
- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md): how it works inside, and where it runs (the VM, networks, request path)
- [`docs/DECISIONS.md`](docs/DECISIONS.md): the choices I made and what I gave up, including the deployment ones
- [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md): the environment, the pipeline from `git push` to live, credentials, settings, deploying and rolling back by hand, and what I ran
- [`docs/OBSERVABILITY.md`](docs/OBSERVABILITY.md): metrics, exporters, dashboards, alerts, Alertmanager and limits
- [`docs/OPERATIONS.md`](docs/OPERATIONS.md): scans, backups and restore, logs, TLS, what to do when something fails, and connecting it to my other projects
- [`docs/API.md`](docs/API.md): endpoints, error codes and a walk through it with real output
- [`docs/TESTING.md`](docs/TESTING.md) and [`docs/load-test.md`](docs/load-test.md): how I checked it, including the deployment tests
- [`docs/incidents.md`](docs/incidents.md): bugs I found and how I fixed them

## Screenshots

The admin screenshots below are from the dashboard on my laptop on 2026-12-15, with test data.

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

## Limits

- One VM: every deploy restarts the gateway container, so requests fail for a few seconds. No blue/green, no canary, no staging environment.
- Pull requests and branch protection are not enforced. I push to `main` on a solo repo; CI still gates the image and the deploy.
- Alertmanager runs with receiver `none`, so alerts show on the Alertmanager and Prometheus pages only and nothing is sent outside the VM. Database backups are on the same VM until I run `scripts/pull-backups.sh` on my Mac by hand.
- The container images on ghcr.io are public. Whether Oracle reclaims an almost idle instance on a Pay As You Go account is not verified.
- Sasta Ollama runs only on my Mac and is not deployed; on the VM the Hugging Face router is the only provider.
- No automated test calls the real Hugging Face router. The tests use a local stand-in; the only record of real answers is the requests screenshot above and one question through the live site.
- Health and breaker state live in each gateway process, so several copies would each keep their own.
- No limit on how many streams one key can keep open at once.
- Token counts are estimated from characters when a provider does not report usage.
- Usage rows still in memory are lost if the process is killed.
- There is no automated browser test of the dashboard. It has unit tests and a build check only.
- `scripts/deploy.sh` and `ops/vm-deploy` are tested against a fake `docker`, not a real one; the rest of what I know about them comes from real runs on the VM ([`docs/TESTING.md`](docs/TESTING.md#deployment-tests)).
