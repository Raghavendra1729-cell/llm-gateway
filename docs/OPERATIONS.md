# Operations

What to do when something is wrong, how the data is backed up, and how to run the gateway on a laptop. How a version gets onto the server is in [DEPLOYMENT.md](DEPLOYMENT.md); metrics, dashboards, alerts and logs in Grafana are in [OBSERVABILITY.md](OBSERVABILITY.md).

On the server every command below runs in `/srv/gateway`. `COMPOSE_FILE` in its `.env` names the production files, so a plain `docker compose` means the production stack.

## Health and status

| Endpoint | For |
|---|---|
| `GET /health` | The process is up. The container health check uses it, and it checks nothing else |
| `GET /ready` | 200 only when Redis and Postgres both answer, else 503 with `failed` |
| `GET /v1/status` | The deployed version and, per provider, whether it can be used |

## When something is wrong

| Symptom | Check | Fix |
|---|---|---|
| Site does not load, or shows a 502 after 15 seconds | `curl -I https://gateway-raghav.duckdns.org/health`; `docker compose ps`; `docker compose logs --tail 100 gateway` | A 502 comes from Caddy: it waited 15 s for the gateway. If the gateway is restarting, read its log. If nothing answers at all, `docker compose logs caddy` |
| A deploy run is red | The run's log; `ssh ... status`; `/srv/deploy/deploys.log` | Depends on the exit code, see [below](#a-deploy-run-is-red) |
| The new version passed the checks but is wrong | `/v1/status` version, the dashboards | Roll back, see [below](#a-deploy-run-is-red) |
| `/ready` says redis | `docker compose logs redis` | `docker compose restart redis`, see [below](#redis-or-postgres-is-not-ready) |
| `/ready` says postgres | `docker compose logs postgres` | `docker compose restart postgres`, see [below](#redis-or-postgres-is-not-ready) |
| A provider is down | `/v1/status`, `GET /admin/providers` | Nothing to do: the health check skips it. To take one out by hand: `POST /admin/providers/<name>/disable` |
| Every provider for an alias is down | `/admin/providers` and the provider itself | On the VM that means the Hugging Face router or the token, see [below](#hugging-face-does-not-answer) |
| HF answers 401, 402 or 403 | `docker compose logs gateway \| grep "rejected our credentials"` | Fix the token or the credit, then enable `hf` again, see [below](#hugging-face-does-not-answer) |
| HF budget used up | The key's `tokens_used_today` | Wait for UTC midnight, or raise the budget, see [below](#hugging-face-does-not-answer) |
| 503 `usage_backlog_full` with Postgres up | `gateway_usage_slots_held` in `/metrics` | The gateway is overloaded, or a slot leaked. If it stays above 0 with no requests running, restart the gateway and write down what happened |
| A gateway key leaked | | `PATCH /admin/keys/<id>` with `{"active": false}`. It stops working at once |
| Admin key leaked | | Change `ADMIN_KEY` in `.env` and `docker compose up -d gateway`. The old one stops working on restart |
| HF token leaked | | Revoke it on Hugging Face, put the new one in `.env`, `docker compose up -d gateway` |
| Dashboard says too many attempts | The addresses with wrong keys, see [below](#too-many-admin-logins) | Wait the time it shows, or clear the count |
| Certificate not issued | `docker compose logs caddy` | See [TLS](#tls) |
| Prometheus shows the gateway target down | Prometheus page, Status, Targets; `monitoring/metrics_token` | Run a deploy, see [below](#a-prometheus-target-is-down) |
| Prometheus shows the Diablo target down | `/srv/gateway/monitoring/diablo_token` | Run a Diablo deploy, see [below](#a-prometheus-target-is-down) |
| `docker compose up` started the wrong stack | `docker compose ps` shows the mock containers, or no Caddy | `COMPOSE_FILE` must be in `/srv/gateway/.env`. Stop the wrong stack |
| Disk full | `df -h`, `docker system df` | See [Disk and pruning](#disk-and-pruning) |

### A deploy run is red

- **Exit 1:** it already rolled back. Fix the cause and push again.
- **Exit 2:** the rollback failed too, see [When a rollback fails](DEPLOYMENT.md#when-a-rollback-fails).
- **Exit 3:** refused with nothing touched. Read the message (pull failed, wrong image, older commit).

If the new version passed the checks but is wrong, `ssh ... rollback`, or run **deploy** with `action` = `rollback` from the Actions tab. That changes the code only: if the last deploy changed the database, restore the pre-deploy dump as well.

### Redis or Postgres is not ready

- **Redis is stopped** (connection refused). Requests still work at up to `FALLBACK_RPM` (10) per key per process and the key's tpm still applies. The daily budget is not checked in this mode.
- **Redis is up but not answering.** Requests get 503 `limiter_unavailable` until it answers again.
- **After a Redis restart** the budgets rebuild from the Postgres usage rows on the next request.
- **Postgres is down.** Requests are still served while the usage queue has room (`USAGE_BUFFER_MAX`), and the rows are written when Postgres returns. When the queue is full new requests get 503 `usage_backlog_full`. Keys that are not in the Redis key cache cannot be checked.

### Hugging Face does not answer

- **No usable provider.** Clients get 503 `no_provider_available` with `Retry-After`, and Diablo's chat answers `model_unavailable`.
- **401, 402 or 403.** The token is wrong or the account is out of credit. Requests fail over, but there is no other provider on the VM, so clients get an error. `hf` stays down until I enable it again, because a good health ping does not bring it back. Fix the token or the credit, then `POST /admin/providers/hf/enable` or restart the gateway.
- **Budget used up.** Clients of that key get 429 `budget_exceeded` until UTC midnight. Raise the key's `daily_tokens` with `PATCH /admin/keys/<id>` only if the spend is expected.

### Too many admin logins

10 wrong admin keys came from this address. If nobody here typed a wrong key, someone at this address is guessing. A wrong key is not logged, but each address has a counter in Redis. To list them, and to clear one at once:

```bash
docker compose exec redis redis-cli -a <REDIS_PASSWORD> --scan --pattern 'rl:admin:*'
docker compose exec redis redis-cli -a <REDIS_PASSWORD> del rl:admin:<address>
```

The `admin action` lines in the log show what was changed with the right key and from where.

### A Prometheus target is down

The token file must match the app's `METRICS_TOKEN` and be readable by user 65534. A deploy of the gateway rewrites `metrics_token`, and a deploy of Diablo writes `diablo_token`. Or fix the owner of the file and restart Prometheus.

## Backups and restore

- **What.** `scripts/backup.sh` dumps the gateway's Postgres with `pg_dump -Fc`, checks the file with `pg_restore --list`, and writes it with mode 600 to `/srv/backups/gateway/gateway-<UTC time>.dump`. After a good dump it also writes `/srv/backups/metrics/backup_gateway.prom` (mode 644, atomic rename) so `node_exporter`'s textfile collector exposes the last dump timestamp and size.
- **What is in it.** Postgres holds the keys, usage rows, refusal counters and provider events. Redis is not backed up: it holds only what can be rebuilt (rate-limit buckets, the key cache, revocation markers, admin login counters). Budgets rebuild from the usage rows on the next request, and a revoked key stays revoked after a Redis loss because `active` is false in Postgres.
- **When.** Cron on the server at 03:15 for the gateway and 03:30 for Diablo (`ops/crontab.example`). `deploy.sh` also takes a dump tagged `pre-deploy` before a deploy that changes `app/db/migrations`.
- **How long.** Daily dumps are kept 14 days, `pre-deploy` dumps 30. Every run adds a line to `/srv/backups/backups.log`, and the `BackupStale` alert watches the age of the last good dump.
- **A second copy on my Mac.** `scripts/pull-backups.sh` asks the server for the sha256 of every dump, copies the missing ones and compares every checksum. It never deletes or replaces a local copy, so a damaged file on the server cannot spread. The dumps hold usage rows and key hashes, so the folder is private (mode 700):

  ```bash
  BACKUP_SSH=<my login>@<host> BACKUP_KEY=~/.ssh/<key> BACKUP_KNOWN_HOSTS=~/.ssh/<file> scripts/pull-backups.sh
  ```

- **Restore test.** `scripts/restore-test.sh` restores the newest dump into a throwaway Postgres container without network, compares the row counts of four tables with the live database, removes the container, and exits non-zero if something does not fit. The crontab file has a reminder to run it once a month. I ran it on fresh dumps before the reboot in December 2026.
- **Restore for real.** `docker compose stop gateway`, then `docker compose exec -T postgres pg_restore -U gateway -d gateway --clean --if-exists < /srv/backups/gateway/<file>.dump`, then start it. Try it first on a throwaway database.

## Logs

Every log line is one JSON object on stdout (`docker compose logs gateway`). Only uvicorn's own lines at the start and the stop are plain text. Fields: `ts` (UTC, milliseconds), `level`, `logger`, `msg`, `request_id`, plus any extra fields of that line. The access log of uvicorn is off; the gateway writes its own line instead.

- **Request id.** The `request_id` field. It is the client's `X-Request-Id` when that is valid, otherwise `req_` plus 12 hex characters. The response carries it back in `X-Request-Id`. Diablo sends its own id to the gateway, so one request can be followed through both services:

  ```bash
  cd /srv/diablo && docker compose logs diablo | grep <request id>
  cd /srv/gateway && docker compose logs gateway | grep <request id>
  ```

  `GET /admin/requests?client_request_id=<id>` finds the usage row.
- **Chat request line.** `"msg": "chat request"`, logger `gateway.access`, with `gateway_request_id`, `key_prefix`, `alias`, `provider`, `status`, `prompt_tokens`, `completion_tokens`, `failovers`, `ttft_ms`, `total_ms`, `gateway_ms`. Never the key, never the prompt.
- **Admin action line.** `"msg": "admin action"` with `action`, `target` and `client` (the address, see `TRUST_X_FORWARDED_FOR`). Find them with `docker compose logs gateway | grep "admin action"`.
- **Level.** `LOG_LEVEL` (default `INFO`).

The prod file sets the `json-file` driver with `max-size: 10m` and `max-file: 5` on every service (the monitoring files do the same for Prometheus, Grafana, Loki, Alloy, Alertmanager and the exporters), so each container keeps at most about 50 MB of logs. Alloy also sends the lines to Loki, where the **Logs** dashboard keeps them for 3 days, also across deploys ([OBSERVABILITY.md](OBSERVABILITY.md#logs)). If Loki is down, `docker compose logs <service>` still has the lines of the containers that run now.

## TLS

Caddy gets and renews the Let's Encrypt certificates for both host names and keeps them in the `caddydata` volume. If a certificate is not issued, read `docker compose logs caddy`: the name in `SITE_ADDRESS` must resolve to the server, and ports 80 and 443 must be open both in the Oracle security list and in the server's iptables.

## Memory limits

Without a limit, one container with a leak takes memory from all the others before the kernel picks something to kill. With one, only that container is killed, Docker starts it again, and the `ContainerOutOfMemory` alert fires. `ContainerMemoryNearLimit` warns at 90% before that.

| Container | Limit | Highest use, 22 to 26 December 2026 |
|---|---|---|
| gateway | 768 MB | 75 MB |
| Postgres | 1 GB | 34 MB |
| Redis | 256 MB | 9 MB |
| Caddy | 256 MB | 27 MB |
| Prometheus, Grafana | 1 GB each, and half a CPU each | 156 MB, 69 MB |
| cAdvisor, Loki, Alloy | 256 MB each | cAdvisor 61 MB |
| Alertmanager and the other exporters | 128 MB each | |

At least 8.6 GB of the 12 GB stayed available in those days, before Loki and Alloy were added.

Redis drops the keys used least recently at 192 MB, before it reaches its container limit. Dropping one is safe: a missing rate-limit bucket starts full again, a budget is counted again from the usage rows, and a key is read again from Postgres. It writes no dump, because a dump taken at the limit would be loaded again on restart.

## Disk and pruning

`deploy.sh` keeps the newest three images of the gateway repository plus the ones a rollback would use, then prunes dangling layers. Dumps are pruned by `backup.sh`. Container logs are capped as above. When the disk fills anyway: `df -h`, `docker system df`, `docker images`, and remove what is old.

## Security scans

Trivy scans the repo and the exact image on every push, and fails on a high or critical finding that has a fix. New findings appear without a commit, so `.github/workflows/security-scan.yml` runs every Monday on the pushed image and the repo, and writes a report about the pinned third-party images.

To run the same scans locally (the repo scan in a fresh clone, because it also reads an `.env` or `.venv` in the folder):

```bash
docker compose build gateway
trivy image --severity HIGH,CRITICAL --ignore-unfixed --exit-code 1 gateway-local
docker run --rm -v "$PWD":/repo aquasec/trivy:latest fs --scanners vuln,secret,misconfig \
  --severity HIGH,CRITICAL --ignore-unfixed --exit-code 1 /repo
```

For a finding in a base image (`python:3.13-slim`, `node:24-alpine`), bump the pinned digest in the `Dockerfile`. For a Python or npm package, bump it in `requirements.txt` or `admin-ui/package.json`, run the tests and push. If it does not apply to how I use the package, put its id in a `.trivyignore` in the repo root with a reason and a date to look again.

## Admin dashboard

The dashboard is a React app in `admin-ui/`, served by the gateway at `/dashboard`: the public example page at `/dashboard/` and the admin pages at `/dashboard/admin`, which ask for the `ADMIN_KEY` on the login screen and keep it in memory only, so a reload logs you out. What to look at when something seems wrong:

- The dot in the top bar. "Reconnecting" means the dashboard cannot reach `/admin`. After 15 seconds the keys, refusals and providers pages say from when their numbers are.
- The provider lanes on the overview. A provider shows "Down" when its health check fails, "Breaker open" after repeated errors, and "Probing" while the breaker lets a test request through. Hugging Face has no health URL, so its state comes from traffic: "No traffic yet" before its first answer, "Up" while it answered in the last 10 minutes, "No recent traffic" after that. The providers page has the same state with a list of events and their times.
- A request id from a client's `X-Request-Id` can be pasted into the filter on the requests page. Each request also has its own link, `/dashboard/admin/requests/<gateway request id>`.

The image holds a built copy of the dashboard, so after changing `admin-ui/` the image has to be rebuilt before `/dashboard` shows the change. For development, with the gateway running on 8100: `cd admin-ui && npm ci && npm run dev`, then open http://localhost:5174/dashboard/ (Vite forwards `/admin`, `/public` and `/v1` to port 8100).

## Running it on a laptop

The [README](../README.md#run-it) has the quick start. The aliases `main` and `small` need a real provider: Hugging Face (with `HF_TOKEN`) or Sasta Ollama. With `ADMIN_KEY` empty the stack starts, but every `/admin` call gets 503 `admin_disabled`. For the example-traffic button, make a key with `POST /admin/keys` and put it after `DEMO_KEY=` in `.env`.

Ports, all on 127.0.0.1: gateway 8100, Postgres 5433, Redis 6380, mocks 9100 and 9101. `GATEWAY_PORT`, `POSTGRES_PORT`, `REDIS_PORT`, `MOCK_PORT` and `MOCK_B_PORT` change them, and `GATEWAY_BIND=0.0.0.0` opens the gateway to other machines. The tests need Python 3.13 and Node 24, the load tests need k6. `docker compose down -v` deletes the database volume.

To run the app itself outside Docker:

```bash
docker compose up -d postgres redis mock mock-b
python3.13 -m venv .venv && source .venv/bin/activate && pip install -r requirements-dev.txt
uvicorn app.main:create_app --factory --port 8100
```

The pages under `/dashboard` are a 404 until `npm run build` has run once in `admin-ui/`.

### With Hugging Face

The provider `hf` talks to the Hugging Face router and is skipped while `HF_TOKEN` is empty.

1. Make a fine-grained token on huggingface.co with the "Make calls to Inference Providers" permission, and put it in `.env`: `HF_TOKEN=hf_...`. Leave `HF_URL` empty.
2. `docker compose up -d gateway`, so it reads the new value.
3. Send a request with `"model": "main"`. `x-gateway-provider: hf` in the answer means it worked. Every `main` request spends credit.

The model ids are in `providers.yaml`. With a wrong token (401, 403) or an empty account (402) the request goes to the next provider, `hf` is marked down, and the log says "provider rejected our credentials". A wrong model id (404) logs "provider does not know our model or url".

### With Sasta Ollama and Diablo

[Sasta Ollama](https://github.com/Raghavendra1729-cell/sasta-ollama) is my own model server and runs only on the Mac. [Diablo](https://github.com/Raghavendra1729-cell/Diablo) is the chat agent that calls this gateway.

1. Start Sasta Ollama. From inside Compose the gateway finds it at `http://host.docker.internal:8000`, the default. Outside Docker, set `SASTA_URL=http://localhost:8000`. If Sasta has a shared secret, put it in `SASTA_SHARED_SECRET`.
2. `curl localhost:8100/v1/status` shows `sasta` with `"healthy": true` within a few seconds.
3. Make Diablo's key with a limit per visitor: `docker compose exec gateway python -m scripts.seed_key --name diablo-local --rpm 60 --tpm 20000 --daily 300000 --user-rpm 10`.
4. In Diablo's `.env` set `GATEWAY_URL=http://localhost:8100/v1` and `GATEWAY_KEY` to that key.

| Alias | Goes to |
|---|---|
| `main` (Diablo's chat turns) | Hugging Face when `HF_TOKEN` is set, else Sasta |
| `small` (one short email-cleanup call) | Sasta when it is healthy, else Hugging Face |

A request with `response_format` or `tools` skips Sasta, which does not support them. With no usable provider the caller gets 503 `no_provider_available`.

### Running Prometheus and Grafana on a laptop

Both token files must exist first. With `METRICS_TOKEN` empty they can stay empty; otherwise write the token without a newline at the end.

```bash
touch monitoring/metrics_token monitoring/diablo_token
grep '^METRICS_TOKEN=' .env | cut -d= -f2- | tr -d '\n' > monitoring/metrics_token
docker compose -f docker-compose.yml -f docker-compose.monitoring.yml up -d
```

Prometheus is at http://localhost:9090, Alertmanager at http://localhost:9093 and Grafana at http://localhost:3001/grafana/ (user `admin`, password `admin-local` when `GRAFANA_ADMIN_PASSWORD` is empty, which is fine only because the port is bound to 127.0.0.1). A project that is not running shows as DOWN; nothing else depends on it.
