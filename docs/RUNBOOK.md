# Runbook

How to run the gateway, connect it to the other two projects, deploy it, and what to do when something breaks.

## Run it locally

    cp .env.example .env          # set ADMIN_KEY to a random string of 32+ characters
    docker compose up -d --build

This starts Postgres (host port 5433), Redis (6380), two mock providers (9100 and 9101) and the gateway (8100). All of them are published on 127.0.0.1 only, so other machines cannot reach them; `GATEWAY_BIND=0.0.0.0` in `.env` opens the gateway port to the network. Nothing needs a hosted key. With `HF_TOKEN` empty the Hugging Face provider is "unconfigured" and skipped, so `main` and `small` go to Sasta Ollama when it is up and otherwise get 503 `no_provider_available`. The `mock` alias (mock, then mock-b) is for tests and demos. The README has the steps to switch Hugging Face on. `docker compose ps` shows the gateway as healthy once its `/health` check passes. Host ports can be changed with `GATEWAY_PORT`, `POSTGRES_PORT`, `REDIS_PORT`, `MOCK_PORT` and `MOCK_B_PORT`.

`KEY_CACHE_SECRET` signs the names of cached key records in Redis. If it is empty, each process makes a random one, which is fine for one process. Set it when several gateway processes share one Redis, so they find each other's entries and revocation markers.

Check it:

    curl localhost:8100/health
    curl localhost:8100/ready          # 200 only when Redis and Postgres both answer
    curl localhost:8100/v1/status      # public: provider name, healthy, last seen

Create a key and send a request:

    docker compose exec gateway python -m scripts.seed_key --name me --rpm 60 --tpm 20000 --daily 300000
    curl localhost:8100/v1/chat/completions \
      -H "Authorization: Bearer <key>" -H "Content-Type: application/json" \
      -d '{"model": "main", "messages": [{"role": "user", "content": "hi"}]}'

`/metrics` is open when `METRICS_TOKEN` is empty, which is fine on a laptop (the gateway logs a warning at startup). When it is set, Prometheus must send it:

    scrape_configs:
      - job_name: gateway
        authorization: {credentials: <METRICS_TOKEN>}
        static_configs: [{targets: ["gateway:8100"]}]

Metric labels carry alias, provider, status and limit kind only, never a key or a user id.

Stop with `docker compose stop` or `down`. Compose waits up to 30 s for the gateway. Open streams are cut after 10 s, their rows are written and the usage queue is flushed before it exits. Rows still in memory are lost if the process is killed. Postgres data lives in the `pgdata` volume; `docker compose down -v` deletes it.

## Admin dashboard

The dashboard is a React app in `admin-ui/`. It asks for the `ADMIN_KEY` on the login screen and keeps it in memory only, so a reload logs you out. The key has to be at least 32 characters, or the admin API stays off (503 `admin_disabled`) and the gateway logs `admin API off` at startup.

For development, with the gateway running on 8100:

    cd admin-ui && npm ci && npm run dev      # open http://localhost:5174/dashboard/

Vite forwards `/admin` and `/v1` to the gateway on 8100.

The Docker image builds the dashboard in a Node stage and the gateway serves it at `http://localhost:8100/dashboard`. Outside Docker, run `npm run build` first; the gateway mounts `admin-ui/dist` when that folder exists.

The image holds a built copy of the dashboard, so after changing `admin-ui/` the gateway image has to be rebuilt (`docker compose up -d --build gateway`) before `/dashboard` shows the change.

What to look at when something seems wrong:

- The dot in the top bar. "Reconnecting" means the dashboard cannot reach `/admin`; the numbers on screen are from the time it shows, and they dim after 15 seconds.
- The provider lanes on the overview. A provider shows "Down" when its health check fails, "Breaker open" after repeated errors, and "Probing" while the breaker lets a test request through. Hugging Face has no health URL, so its state comes from traffic: "No traffic yet" before its first answer, "Up" while it answered in the last 10 minutes, "No recent traffic" after that. The providers page has the same state with a list of events and their times.
- A request id from a client's `X-Request-Id` can be pasted into the filter on the requests page. Each request also has its own link, `/dashboard/requests/<gateway request id>`.

## Run outside Docker

To run the gateway outside Docker (for development), keep Postgres and Redis in Compose and run:

    docker compose up -d postgres redis mock mock-b
    python3.13 -m venv .venv && source .venv/bin/activate && pip install -r requirements-dev.txt
    uvicorn app.main:create_app --factory --port 8100

Outside Docker, set `SASTA_URL=http://localhost:8000` in `.env`, because `host.docker.internal` only works from inside a container.

## Connected mode (all three projects on this laptop)

The wiring is config only.

| Piece | Address |
|---|---|
| Gateway | `http://localhost:8100/v1` |
| Sasta Ollama | `http://localhost:8000/v1` on the Mac, `http://host.docker.internal:8000` from inside Compose |
| Alias `small` | Sasta when its health check passes, else Hugging Face if `HF_TOKEN` is set, else 503 |
| Alias `main` | Hugging Face if `HF_TOKEN` is set, else Sasta when its health check passes, else 503 |

Steps:

1. Start Sasta Ollama on the Mac (its own repo). Its health URL is `http://localhost:8000/health`.
2. In the gateway's `.env`, leave `SASTA_URL` empty when the gateway runs in Compose (the default is `host.docker.internal:8000`). If Sasta checks a shared secret, put the same value in `SASTA_SHARED_SECRET`; the gateway sends it as `X-Shared-Secret` on requests and health checks.
3. `docker compose up -d`. Within a few seconds `curl localhost:8100/v1/status` shows `sasta` with `"healthy": true`.
4. Create Diablo's key, with a per-visitor limit:

       docker compose exec gateway python -m scripts.seed_key --name diablo-local --rpm 60 --tpm 20000 --daily 300000 --user-rpm 10

5. In Diablo's config set the base URL to `http://localhost:8100/v1` and the API key to the printed key. Diablo's chat turns use `main`, so with `HF_TOKEN` set every one of them tries Hugging Face first and spends credit. It sends the OpenAI `user` field with a hashed visitor id and an `X-Request-Id`.

What Diablo sees when a limit is hit: HTTP 429 with `Retry-After` and one of these `error.code` values:

| Code | Meaning |
|---|---|
| `rate_limit_exceeded` | the key's requests or tokens per minute |
| `user_rate_limit_exceeded` | this visitor's requests per minute inside the key |
| `budget_exceeded` | the key's daily token budget |

To follow one question through the gateway, search the gateway logs for the `X-Request-Id` Diablo sent (`docker compose logs gateway | grep req_7f3a`) or use `GET /admin/requests?client_request_id=req_7f3a`.

## Deploy (not done yet)

Nothing is deployed. What exists and has been run locally: the Dockerfile and the Compose file. What exists but has not run, because the repo has not been pushed: the GitHub Actions workflow (`.github/workflows/ci.yml`: ruff, tests with Postgres and Redis service containers, Docker build, Trivy scan of the image that fails on high or critical findings).

For a real host I would use one small VM running this same Compose file plus Caddy in front for HTTPS:

1. Create the VM (I want to do this with Terraform; not written yet). Open ports 80 and 443, and 22 from my IP only. Postgres and Redis stay on the Compose network and are not published to the host.
2. Clone the repo on the VM. The Compose file builds the images from the source (`gateway-local`, `gateway-mock`) and nothing is pushed to a registry, so the two Compose files alone are not enough. Add a `.env` (mode 600) with `ADMIN_KEY`, `METRICS_TOKEN`, `HF_TOKEN`, `POSTGRES_PASSWORD` and `REDIS_PASSWORD`. Set `KEY_CACHE_SECRET` if more than one gateway process will run.
3. Put Caddy in front. The Compose files have no Caddy service yet. `docker-compose.prod.yml` publishes no port, so Caddy has to run as a container on the same Compose network, where the name `gateway` resolves. It gets a certificate on its own, and this Caddyfile keeps `/metrics` off the internet while passing `/v1`, `/admin` and `/dashboard` (the dashboard is meant to be reached from anywhere; see "Deploying with the dashboard"):

       gateway.example.com {
           respond /metrics 404
           reverse_proxy gateway:8100
       }
4. `docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build`, then the smoke test: `curl https://<host>/ready` and one request on the `mock` alias (the mocks only start with `--profile mocks`).
5. Roll back by checking out the previous commit and running the same command again. The images have no version tags.

`docker-compose.prod.yml` goes on top of the local file. It refuses to start until `.env` has `POSTGRES_PASSWORD` and `REDIS_PASSWORD` (letters and digits only, they are put into the connection URLs), publishes no port on the host, so no `ports:` line has to be removed by hand, drops the `host.docker.internal` entry, and leaves the mocks out. Postgres only reads its password when the data volume is first created, so set it before the first start. Checked with `docker compose config` only, not on a host.

## Deploying with the dashboard

The dashboard has one login: the `ADMIN_KEY`. To put it on a public host:

1. Generate a long random key and put it in `.env` (mode 600):

       python3 -c "import secrets; print(secrets.token_urlsafe(32))"

   Anything shorter than 32 characters turns the admin API off.
2. Serve it over HTTPS only. The key travels in a header on every admin call, so plain HTTP would show it to anyone on the path. Caddy (above) gets a certificate on its own; do not publish port 8100 to the internet, only Caddy's 443.
3. Set `TRUST_X_FORWARDED_FOR=true`, because failed logins are limited per client address and behind Caddy every request comes from Caddy's address: with it off, all visitors share one bucket and anyone can lock the dashboard. Leave it `false` when nothing sits in front: then the header is ignored, otherwise any caller could send a new address with every guess. Caddy replaces the header with the address it saw, and the gateway reads only the last entry.
4. After the `up -d` above, check `docker compose logs gateway | grep "admin API"` says `admin API on` with `trust_x_forwarded_for` as expected.

After 10 wrong keys from one address, every admin call from it gets 429, even with the right key, until attempts refill (one per minute, so at most 10 minutes after the wrong keys stop). The dashboard shows how long to wait. This is a trade-off I accept: someone on the same network as me can lock me out for that long. The long random key is what really protects the dashboard; the limit is a second layer. If I am locked out and cannot wait: `docker compose exec redis redis-cli del rl:admin:<my address>`. When `REDIS_PASSWORD` is set, Redis refuses that without the password: `docker compose exec redis redis-cli -a <password> del rl:admin:<my address>`. To keep the dashboard off the internet entirely, add `@admin path /admin* /dashboard*` and `respond @admin 404` for every address except mine (`not remote_ip <my ip>`) to the Caddyfile; I do not, because I log in from different networks.

## When something breaks

| Problem | What to do |
|---|---|
| `/ready` says redis | If Redis is stopped (connection refused), requests still work at up to `FALLBACK_RPM` (10) per key per process and the key's tpm still applies. The daily budget is not checked in this mode. If Redis is up but not answering, requests get 503 `limiter_unavailable` until it answers again. Restart Redis: `docker compose restart redis`. Budgets rebuild from Postgres usage rows on the next request. |
| `/ready` says postgres | Requests are still served while the usage queue has room (`USAGE_BUFFER_MAX`); rows are written when Postgres returns. When the queue is full new requests get 503 `usage_backlog_full`. Restart Postgres: `docker compose restart postgres`. Keys that are not in the Redis key cache cannot be checked while Postgres is down. |
| A provider is down | Nothing to do: the health check skips it and `/v1/status` shows it. To take one out by hand: `POST /admin/providers/<name>/disable`. |
| Every provider for an alias is down | Clients get 503 `no_provider_available` with `Retry-After`. Check `/admin/providers` and the provider itself. |
| HF budget used up | Clients of that key get 429 `budget_exceeded` until UTC midnight. Raise the key's `daily_tokens` with `PATCH /admin/keys/<id>` only if the spend is expected. |
| A gateway key leaked | `PATCH /admin/keys/<id>` with `{"active": false}`. It stops working at once (see the key revocation decision). |
| Admin key leaked | Change `ADMIN_KEY` in `.env` and `docker compose up -d gateway`. The old one stops working on restart. |
| Dashboard says too many attempts | 10 wrong admin keys came from this address. Wait the time it shows, or `docker compose exec redis redis-cli del rl:admin:<address>` (with `-a <password>` after `redis-cli` when `REDIS_PASSWORD` is set). If nobody here typed a wrong key, someone at this address (or, with `TRUST_X_FORWARDED_FOR` off behind a proxy, anyone) is guessing. `docker compose logs gateway | grep "admin action"` shows what was changed and from where. |
| HF answers 401, 402 or 403 | The token is wrong or the account is out of credit. Requests fail over to the next provider and `hf` stays down until I enable it again, because a good health ping does not bring it back. Fix the token or the credit, then `POST /admin/providers/hf/enable` (or restart the gateway after changing the token). |
| 503 `usage_backlog_full` with Postgres up | The gateway is overloaded, or a slot leaked. `/metrics`: `gateway_usage_slots_held` should drop to 0 when no requests are running; if it stays above 0, restart the gateway and write down what happened. |
| HF token leaked | Revoke it on Hugging Face, put the new one in `.env`, `docker compose up -d gateway`. |
| Disk filling up | `docker system df`, then `docker image prune`. Usage rows are about 200 bytes each. |
