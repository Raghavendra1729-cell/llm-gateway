# LLM Gateway

[![CI](https://github.com/Raghavendra1729-cell/llm-gateway/actions/workflows/ci.yml/badge.svg)](https://github.com/Raghavendra1729-cell/llm-gateway/actions/workflows/ci.yml)

One service in front of every model call my projects make. It checks the caller's key, applies rate limits and a daily token budget, moves to the next provider when one fails, and records what each request used. I wrote it because my projects share one small Hugging Face credit, and something had to count who spends it.

**Live: https://gateway-raghav.duckdns.org**

<p>
  <img src="docs/images/page.png" width="74%" alt="The top of the public page: what the gateway does, and four measured results, 12,001 of 12,001 requests answered at 400 a second, 2.0 ms added to a typical request, 1,501 of 1,501 answered while a provider was killed, 21 seconds until a broken release was rolled back">
  <img src="docs/images/phone.png" width="23%" alt="The public page on a phone, with the button that starts 45 example requests and the result of the last run">
</p>

On the page you can send one request and see every step it takes, break a provider on purpose, or start 45 example requests and watch the limits and failovers. Everything there goes through the real gateway to simulated providers, so it costs no AI tokens. The real traffic comes from my chat agent [Diablo](https://github.com/Raghavendra1729-cell/Diablo) ([live](https://diablo-raghav.duckdns.org)) and is only on the admin pages.

## What I measured

| What | Result |
|---|---|
| 400 requests per second for 30 s | 12,001 of 12,001 answered. Median 23.5 ms through the gateway, 21.5 ms without it (the provider takes 20 ms) |
| A provider is killed during 50 requests per second | 1,501 of 1,501 answered |
| A provider hangs during 100 requests per second | median 25 ms, down from 2,617 ms after I gave every provider its own connection pool (one run each). Requests already waiting on it wait out its 10 s timeout |
| CPU per request at 400 per second | 1.55 ms instead of 1.8, about 15% less, in the build with uvloop, httptools and hiredis |
| A new version starts, at about 10 requests per second | 0 of 1,810 failed in six deploys, because the web server (Caddy) holds the requests meanwhile. Before that it was 336 of 1,578 ([29 December 2026](docs/DEPLOYMENT.md#what-a-visitor-notices)) |
| A release that cannot start | the server went back to the old version by itself after 21 s |
| Live site, 24 hours on 27 December 2026 | the gateway added at most 1 ms to half of the requests, counted in whole milliseconds after the key check (mostly my own tests and example traffic) |

The first five are from my laptop (Apple M2) in December 2026, with the load generator on the same machine and simulated providers. Every load and failure run and its file is in [docs/load-test.md](docs/load-test.md), the release test in [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md#what-i-ran). The server has a [public Grafana dashboard](https://gateway-raghav.duckdns.org/grafana).

## How it works

<p>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/architecture-dark.svg">
    <img src="docs/images/architecture.svg" alt="How one request goes through the LLM Gateway. The caller, Diablo or any OpenAI client, sends it to one FastAPI process, which does five steps. 1, Key: is the key active? The result is cached in Redis for 60 seconds. 2, Route: which providers have this model and are up. 3, Limits: requests, tokens and the daily budget, counted in Redis. 4, Provider: it calls the first provider, and the next one if that fails. 5, Answer: it streams the answer back to the caller, then saves one usage row in Postgres.">
  </picture>
</p>

The blue line is one request through my gateway and back, and grey shows what each step uses. The dashed arrow is taken only when a provider fails before the first byte of its answer.

- One Lua script in Redis checks all limits, so a request takes from every bucket or from none.
- Failover stops at the first byte. After that, a second provider would mix text from two models.
- On the server, Hugging Face is the only real provider, so there you see failover only with the simulated ones. On my laptop [Sasta Ollama](https://github.com/Raghavendra1729-cell/sasta-ollama) is the second one.
- A circuit breaker and health checks skip a failing provider, and each provider has its own connections, so one that hangs cannot block the others.
- A request reserves its place in the usage queue before the provider is called. When the queue is full it gets a 503 instead of running uncounted.
- Keys are stored as hashes. Prompts and answers are never stored or logged.

The reasons are in [docs/DECISIONS.md](docs/DECISIONS.md), and what happens when each part fails is in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Run it

You need Docker with Compose. Nothing here calls a paid model: the name `mock` goes to two fake providers.

```bash
cp .env.example .env      # put a random string of 32+ characters after ADMIN_KEY=
docker compose up -d --build
KEY=$(docker compose exec -T gateway python -m scripts.seed_key --name me --rpm 60 --tpm 20000 --daily 300000)
curl localhost:8100/v1/chat/completions -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" \
  -d '{"model": "mock", "messages": [{"role": "user", "content": "hi"}]}'
```

Any OpenAI client works the same way: set the base URL to `http://localhost:8100/v1` and the API key to the `gw_` key. The public page is at http://localhost:8100 and the admin pages at http://localhost:8100/dashboard/admin. The buttons on the public page are off until they have a key of their own ([how](docs/OPERATIONS.md#running-it-on-a-laptop)). [docs/API.md](docs/API.md#a-walk-through-it-on-a-laptop) shows a rate limit and a failover with real output, and [docs/OPERATIONS.md](docs/OPERATIONS.md#running-it-on-a-laptop) connects it to Hugging Face, Diablo and Sasta Ollama, my local model server.

## Tests and deployment

```bash
docker compose up -d postgres redis
python3.13 -m venv .venv && source .venv/bin/activate && pip install -r requirements-dev.txt
pytest -q
cd admin-ui && npm ci && npm run lint && npm run typecheck && npx vitest run && npm run build
```

There are more than 490 automated tests. The integration tests run the gateway against a real Postgres and Redis and break things on purpose: they kill a provider, pause Redis, lock the database and hang up in the middle of a stream ([docs/TESTING.md](docs/TESTING.md)).

Every push to `main` runs them in CI. When they pass, CI builds one image, scans it, pushes it, and tells the server over a restricted ssh key which image to pull. The server is a free Oracle Cloud VM. It checks the health and the version of the new container and goes back to the previous one by itself if a check fails ([docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)).

## Docs

| File | What is in it |
|---|---|
| [Architecture](docs/ARCHITECTURE.md) | the path of a request, failover, limits, keys, tables, the server |
| [Decisions](docs/DECISIONS.md) | what I chose, what I rejected, and why |
| [Load tests](docs/load-test.md) | every run with its file |
| [Incidents](docs/incidents.md) | bugs I found and how I fixed them |
| [Deployment](docs/DEPLOYMENT.md) | from `git push` to live, rollback, settings, a new server from zero |
| [Operations](docs/OPERATIONS.md) | what to do when something is wrong, backups, running it on a laptop |
| [Observability](docs/OBSERVABILITY.md) | metrics, dashboards, alerts, logs |
| [API](docs/API.md), [Testing](docs/TESTING.md), [Requirements](docs/REQUIREMENTS.md) | endpoints and errors, what each test proves, what it must do |
