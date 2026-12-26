# LLM Gateway

One service in front of every model call my projects make: it checks the caller's key, applies rate limits and a daily token budget, picks a provider, moves to the next one when a provider fails, and records what each request used. I wrote it because my projects share one small Hugging Face credit, and something had to count who spends it.

**Live: https://gateway-raghav.duckdns.org**

What to try there:

- **Send one request** and see each step it took, and exactly what a caller gets back. Other buttons break a provider, ask for a wrong model or use a wrong key.
- **Run example traffic.** 45 requests go through the real gateway to a simulated provider, so they cost no AI tokens. Failovers, refusals, tokens and latency fill in while it runs.
- **[Live metrics](https://gateway-raghav.duckdns.org/grafana)**, a read-only Grafana dashboard of the server and the apps on it.

The public page shows only example data. The real traffic, from my chat agent [Diablo](https://github.com/Raghavendra1729-cell/Diablo) (https://diablo-raghav.duckdns.org), is on the admin pages.

![The public page on the live site during an example run: 27 of 45 requests sent, with totals, tokens and latency filling in](docs/images/public-live.png)

## What I measured

| What | Result |
|---|---|
| 400 requests per second for 30 s | 12,001 of 12,001 answered. Median 23.5 ms through the gateway, 21.5 ms without it (the provider takes 20 ms) |
| A provider is killed during 50 requests per second | 1,501 of 1,501 answered |
| A provider hangs during 100 requests per second | median 25 ms, down from 2,617 ms after I gave every provider its own connection pool (one run each). Requests already waiting on it wait out its 10 s timeout |
| CPU per request at 400 per second | about 15% less after moving to uvloop, httptools and hiredis (1.8 to 1.55 ms) |
| Live site, last 24 hours on 27 December 2026 | half of the requests got less than 1 ms added by the gateway (mostly my own tests and example traffic) |
| A release that cannot start | the server went back to the old version by itself after 21 s |

The first four are from my laptop (Apple M2), with the load generator on the same machine and a simulated provider. Every run and its file is in [docs/load-test.md](docs/load-test.md); the release test is in [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md#what-i-ran).

## How it works

```mermaid
flowchart LR
    C["Caller: Diablo or<br/>any OpenAI client"] -->|"HTTPS and a gw_ key"| CA["Caddy"]
    CA --> A
    subgraph G["Gateway: one FastAPI process"]
        A["1. Check the key"] --> R["2. List the providers<br/>for the model name"]
        R --> L["3. Rate limits and<br/>daily token budget"]
        L --> P["4. Call a provider,<br/>stream the answer"]
        P --> U["5. Queue one usage row"]
    end
    A <-->|"cached keys"| RE[("Redis")]
    L <-->|"one Lua script"| RE
    A -->|"key not cached"| PG[("Postgres")]
    U -->|"in batches"| PG
    P --> H["First provider"]
    P -.->|"failed before the first byte"| N["Next provider"]
```

The choices that shaped it, with the reasons in [docs/DECISIONS.md](docs/DECISIONS.md):

- One Lua script in Redis checks all limits, so a request takes from every bucket or from none.
- Failover stops at the first byte. After that, a second provider would mix text from two models.
- A circuit breaker and health checks skip a failing provider, and each provider has its own connections, so one that hangs cannot block the others.
- A request reserves its place in the usage queue before the provider is called. When the queue is full it gets a 503 instead of running uncounted.
- Keys are stored as hashes. Prompts and answers are never stored or logged.

[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) follows a request step by step and says what happens when each part fails.

## Run it

You need Docker with Compose. Nothing here calls a paid model: the name `mock` goes to two fake providers.

    cp .env.example .env      # put a random string of 32+ characters after ADMIN_KEY=
    docker compose up -d --build

    KEY=$(docker compose exec -T gateway python -m scripts.seed_key --name me --rpm 60 --tpm 20000 --daily 300000)
    curl localhost:8100/v1/chat/completions -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" \
      -d '{"model": "mock", "messages": [{"role": "user", "content": "hi"}]}'

Any OpenAI client works the same way: set the base URL to `http://localhost:8100/v1` and the API key to the `gw_` key. The public page is at http://localhost:8100 and the admin pages at http://localhost:8100/dashboard/admin. [docs/API.md](docs/API.md#a-walk-through-it-on-a-laptop) shows a rate limit and a failover with real output, and [docs/OPERATIONS.md](docs/OPERATIONS.md#running-it-on-a-laptop) connects it to Hugging Face, Diablo and [Sasta Ollama](https://github.com/Raghavendra1729-cell/sasta-ollama), my local model server.

## Tests and deployment

    docker compose up -d postgres redis
    python3.13 -m venv .venv && source .venv/bin/activate && pip install -r requirements-dev.txt
    pytest -q
    cd admin-ui && npm ci && npm run lint && npm run typecheck && npx vitest run && npm run build

The integration tests run the gateway against a real Postgres and Redis and break things on purpose: they kill a provider, pause Redis, lock the database and hang up in the middle of a stream ([docs/TESTING.md](docs/TESTING.md)).

Every push to `main` runs CI. When it passes, CI builds one image, scans it and pushes it. The server, a free Oracle Cloud VM, pulls exactly that image over a restricted ssh key, checks its health and version, and goes back to the previous one by itself if a check fails. Prometheus, Grafana and Loki watch it. The whole path is in [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).

## Docs

| File | What is in it |
|---|---|
| [Architecture](docs/ARCHITECTURE.md) | the path of a request, the parts, what happens when one fails, the server |
| [Decisions](docs/DECISIONS.md) | what I chose, what I rejected, and why |
| [Load tests](docs/load-test.md) | every run with its file |
| [Incidents](docs/incidents.md) | bugs I found and how I fixed them |
| [Deployment](docs/DEPLOYMENT.md) | from `git push` to live, rollback, settings, a new server from zero |
| [Operations](docs/OPERATIONS.md) | what to do when something is wrong, backups, running it on a laptop |
| [Observability](docs/OBSERVABILITY.md) | metrics, dashboards, alerts, logs |
| [API](docs/API.md), [Testing](docs/TESTING.md), [Requirements](docs/REQUIREMENTS.md) | endpoints and errors, what each test proves, what it must do |

<details>
<summary>More pictures: the admin pages and the phone view</summary>

The admin pages, from my laptop with test data.

![Request log filtered to one provider, with the detail panel open on one request](docs/images/requests.png)

![Keys with their limits and today's tokens against the daily budget](docs/images/keys.png)

![Providers with state, breaker, health check and recent events](docs/images/providers.png)

![Refused requests per minute, key and reason](docs/images/refusals.png)

The public page on a phone.

![The public page at 390 pixels wide](docs/images/phone.png)

</details>
