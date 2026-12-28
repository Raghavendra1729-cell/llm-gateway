# Operations

What to do when something is wrong, how the data is backed up, and how to run the gateway on a laptop. How a version gets onto the server is in [DEPLOYMENT.md](DEPLOYMENT.md); metrics, dashboards and alerts are in [OBSERVABILITY.md](OBSERVABILITY.md).

On the server every command below runs in `/srv/gateway`. `COMPOSE_FILE` in its `.env` names the production files, so a plain `docker compose` means the production stack.

## Health and status

`/health` says that the process is up, and the container health check asks only that. `/ready` is 200 only when Redis and Postgres both answer. `/v1/status` has the running version and says for each provider whether it can be used ([API.md](API.md#system-no-key)).

## When something is wrong

| Symptom | What to do |
|---|---|
| The site shows a 502 after 15 seconds | Caddy waited for the gateway. `docker compose ps`, then `docker compose logs --tail 100 gateway` |
| The site does not answer at all | `docker compose logs caddy` |
| A deploy run is red, or a new version is wrong | See [below](#a-deploy-run-is-red) |
| `/ready` says redis or postgres | `docker compose logs redis`, then `docker compose restart redis` (or `postgres`). What still works is [below](#redis-or-postgres-is-not-ready) |
| A provider is down | `GET /admin/providers`. Nothing to do: the router skips it. To take one out by hand: `POST /admin/providers/<name>/disable` |
| Hugging Face gives errors | See [below](#hugging-face-does-not-answer) |
| 503 `usage_backlog_full` with Postgres up | The gateway is overloaded, or a place in the queue leaked. If `gateway_usage_slots_held` in `/metrics` stays above 0 with no requests running, restart the gateway |
| A gateway key leaked | `PATCH /admin/keys/<id>` with `{"active": false}`. It stops working at once |
| The admin key or the Hugging Face token leaked | Put a new one in `.env` and run `docker compose up -d gateway`. Revoke the old token on Hugging Face |
| The dashboard says too many attempts | See [below](#too-many-admin-logins) |
| A certificate is not issued | See [TLS](#tls) |
| Prometheus shows a target down | See [below](#a-prometheus-target-is-down) |
| `docker compose up` started the wrong stack (`docker compose ps` shows the mocks, or no Caddy) | `COMPOSE_FILE` must be in `/srv/gateway/.env`. Stop the wrong stack |
| The disk is full | See [Disk and pruning](#disk-and-pruning) |

### A deploy run is red

- **Exit 1:** it already rolled back. Fix the cause and push again.
- **Exit 2:** the rollback failed too, see [When a rollback fails](DEPLOYMENT.md#when-a-rollback-fails).
- **Exit 3:** refused with nothing touched. Read the message (pull failed, wrong image, older commit).

If the new version passed the checks but is wrong, roll back [by hand](DEPLOYMENT.md#deploy-and-roll-back-by-hand). That changes the code only: if the last deploy changed the database, restore the pre-deploy dump as well.

### Redis or Postgres is not ready

- **Redis is stopped.** Requests still work, but at most 10 a minute for each key and without the daily budget.
- **Redis is up but not answering.** Requests get 503 `limiter_unavailable` until it answers again.
- **After a Redis restart** nothing has to be done. The budgets are counted again from the usage rows.
- **Postgres is down.** Requests are served while their key is in the Redis cache (60 s) and the usage queue has room, and the rows are written when Postgres returns. After that they get a 503.

### Hugging Face does not answer

On the server it is the only provider for real requests, so clients get an error, and Diablo's chat answers `model_unavailable`.

- **401, 402 or 403.** The token is wrong or the account is out of credit, and the log says "provider rejected our credentials". Fix it, then `POST /admin/providers/hf/enable` or restart the gateway. It does not come back by itself.
- **Budget used up.** Clients of that key get 429 `budget_exceeded` until UTC midnight. Raise the key's `daily_tokens` with `PATCH /admin/keys/<id>` only if the spend is expected.
- **Other errors.** Nothing to do: after 5 failures the breaker lets only one request every 20 seconds try it, until one works.

### Too many admin logins

10 wrong admin keys came from this address. If nobody here typed a wrong key, someone at this address is guessing. Wait the time it shows. A wrong key is not logged, but each address has a counter in Redis. To list them, and to clear one at once:

```bash
docker compose exec redis redis-cli -a <REDIS_PASSWORD> --scan --pattern 'rl:admin:*'
docker compose exec redis redis-cli -a <REDIS_PASSWORD> del rl:admin:<address>
```

### A Prometheus target is down

The token file (`monitoring/metrics_token` for the gateway, `monitoring/diablo_token` for Diablo) must match the app's `METRICS_TOKEN` and be readable by user 65534. A deploy of the app writes it again.

## Backups and restore

- **What.** `scripts/backup.sh` dumps the gateway's Postgres with `pg_dump -Fc`, checks the file with `pg_restore --list`, and writes it with mode 600 to `/srv/backups/gateway/gateway-<UTC time>.dump`. It also writes the time and size of the last good dump into a file that Prometheus reads through `node_exporter`. The `BackupStale` alert watches the age.
- **Redis is not backed up.** It holds only what can be rebuilt. Budgets are counted again from the usage rows, and a revoked key stays revoked because `active` is false in Postgres.
- **When.** Cron at 03:15 for the gateway and 03:30 for Diablo (`ops/crontab.example`). `deploy.sh` also takes a dump before a deploy that changes `app/db/migrations`.
- **How long.** Daily dumps are kept 14 days, `pre-deploy` dumps 30. Every run adds a line to `/srv/backups/backups.log`.
- **A second copy on my Mac.** `scripts/pull-backups.sh` copies the missing dumps and compares every checksum. It never deletes or replaces a local copy, so a damaged file on the server cannot spread:

  ```bash
  BACKUP_SSH=<my login>@<host> BACKUP_KEY=~/.ssh/<key> BACKUP_KNOWN_HOSTS=~/.ssh/<file> scripts/pull-backups.sh
  ```

- **Restore test.** `scripts/restore-test.sh` restores the newest dump into a throwaway Postgres container without network and compares the row counts of four tables with the live database. The crontab file has a reminder to run it once a month. I ran it on fresh dumps before the reboot in December 2026.
- **Restore for real.** `docker compose stop gateway`, then `docker compose exec -T postgres pg_restore -U gateway -d gateway --clean --if-exists < /srv/backups/gateway/<file>.dump`, then start it. Try it first on a throwaway database.

## Logs

Every log line of the gateway is one JSON object: `ts` (UTC), `level`, `logger`, `msg`, `request_id`, and the fields of that line. `LOG_LEVEL` sets the level (default `INFO`).

- **Request id.** The client's `X-Request-Id` when that is valid, otherwise `req_` plus 12 hex characters. Diablo sends its own id to the gateway, so one request can be followed through both services:

  ```bash
  cd /srv/diablo && docker compose logs diablo | grep <request id>
  cd /srv/gateway && docker compose logs gateway | grep <request id>
  ```

  `GET /admin/requests?client_request_id=<id>` finds the usage row.
- **`"msg": "chat request"`** is written once per call, with the key prefix, alias, provider, status, tokens, failovers and times. Never the key, never the prompt.
- **`"msg": "admin action"`** says what was changed with the admin key and from which address.

Docker keeps at most about 50 MB of logs per container (5 files of 10 MB). Loki has the lines of all containers for 3 days, also across deploys ([OBSERVABILITY.md](OBSERVABILITY.md#logs)).

## TLS

Caddy gets the Let's Encrypt certificates for both host names, renews them about 30 days before they expire, and keeps them in the `caddydata` volume. If a certificate is not issued, read `docker compose logs caddy`: the name in `SITE_ADDRESS` must resolve to the server, and ports 80 and 443 must be open both in the Oracle security list and in the server's iptables.

## Memory limits

Without a limit, one container with a leak takes memory from all the others. With one, only that container is killed, Docker starts it again, and the `ContainerOutOfMemory` alert fires. `ContainerMemoryNearLimit` warns at 90% before that.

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

Redis drops the keys used least recently at 192 MB, before it reaches its limit. Dropping one is safe: a missing rate-limit bucket starts full again, and budgets and keys are read again from Postgres.

## Disk and pruning

`deploy.sh` keeps the newest three images plus the ones a rollback needs, `backup.sh` removes old dumps, and the logs have a limit. When the disk fills anyway: `df -h`, `docker system df`, `docker images`, and remove what is old.

## Security scans

Trivy scans the repo and the exact image on every push, and fails on a high or critical finding that has a fix. New findings appear without a commit, so `.github/workflows/security-scan.yml` scans the pushed image and the repo again every Monday, and writes a report about the pinned third-party images.

To run the same scans locally (the repo scan in a fresh clone, because it also reads an `.env` or `.venv` in the folder):

```bash
docker compose build gateway
trivy image --severity HIGH,CRITICAL --ignore-unfixed --exit-code 1 gateway-local
docker run --rm -v "$PWD":/repo aquasec/trivy:latest fs --scanners vuln,secret,misconfig \
  --severity HIGH,CRITICAL --ignore-unfixed --exit-code 1 /repo
```

For a finding in a base image, bump the pinned digest in the `Dockerfile`. For a Python or npm package, bump it in `requirements.txt` or `admin-ui/package.json`, run the tests and push. If it does not apply to how I use the package, its id goes into a `.trivyignore` in the repo root, with a reason and a date to look again.

## Admin dashboard

The gateway serves the dashboard at `/dashboard`: the public page at `/dashboard/` and the admin pages at `/dashboard/admin`, which ask for the `ADMIN_KEY`. What to look at when something seems wrong:

- **The dot in the top bar.** "Reconnecting" means the dashboard cannot reach the gateway.
- **The provider rows on the overview.** "Down" means that the health check fails, "Breaker open" that there were too many errors, and "Probing" that the breaker lets one request through as a test. Hugging Face has no health check, so its state comes from traffic: "No traffic yet", "Up" when it answered in the last 10 minutes, or "No recent traffic".
- **The filter on the requests page** takes a client's `X-Request-Id`.

The image holds a built copy, so after a change in `admin-ui/` it has to be built again. For development, with the gateway running on 8100: `cd admin-ui && npm ci && npm run dev`, then open http://localhost:5174/dashboard/.

## Running it on a laptop

The [README](../README.md#run-it) has the quick start. With `ADMIN_KEY` empty the stack starts, but every `/admin` call gets 503 `admin_disabled`. For the example-traffic button, make a key with `POST /admin/keys` and put it after `DEMO_KEY=` in `.env`.

Ports, all on 127.0.0.1: gateway 8100, Postgres 5433, Redis 6380, mocks 9100 and 9101. `.env.example` has the settings that change them. The tests need Python 3.13 and Node 24, the load tests need k6. `docker compose down -v` deletes the database volume.

To run the app itself outside Docker:

```bash
docker compose up -d postgres redis mock mock-b
python3.13 -m venv .venv && source .venv/bin/activate && pip install -r requirements-dev.txt
uvicorn app.main:create_app --factory --port 8100
```

The pages under `/dashboard` are a 404 until `npm run build` has run once in `admin-ui/`.

### With Hugging Face

1. Make a fine-grained token on huggingface.co with the "Make calls to Inference Providers" permission, and put it in `.env`: `HF_TOKEN=hf_...`. Without one the provider `hf` is skipped.
2. `docker compose up -d gateway`, so it reads the new value.
3. Send a request with `"model": "main"`. `x-gateway-provider: hf` in the answer means it worked. Every `main` request spends credit.

The model ids are in `providers.yaml`. A wrong one gives a 404, and the log says "provider does not know our model or url".

### With Sasta Ollama and Diablo

[Sasta Ollama](https://github.com/Raghavendra1729-cell/sasta-ollama) is my own model server and runs only on the Mac. [Diablo](https://github.com/Raghavendra1729-cell/Diablo) is the chat agent that calls this gateway.

1. Start Sasta Ollama. From inside Compose the gateway finds it at `http://host.docker.internal:8000`, the default. Outside Docker, set `SASTA_URL=http://localhost:8000`. If Sasta has a shared secret, put it in `SASTA_SHARED_SECRET`.
2. `curl localhost:8100/v1/status` shows `sasta` with `"healthy": true` within a few seconds.
3. Make Diablo's key with a limit per visitor: `docker compose exec gateway python -m scripts.seed_key --name diablo-local --rpm 60 --tpm 20000 --daily 300000 --user-rpm 10`.
4. In Diablo's `.env` set `GATEWAY_URL=http://localhost:8100/v1` and `GATEWAY_KEY` to that key.

Diablo asks for the alias `main` for its answers and for `small` for short helper calls. `main` goes to Hugging Face first and then to Sasta, `small` the other way round. A request with `response_format` or `tools` skips Sasta, which does not support them.

### Running Prometheus and Grafana on a laptop

Both token files must exist first. With `METRICS_TOKEN` empty they can stay empty; otherwise write the token without a newline at the end.

```bash
touch monitoring/metrics_token monitoring/diablo_token
grep '^METRICS_TOKEN=' .env | cut -d= -f2- | tr -d '\n' > monitoring/metrics_token
docker compose -f docker-compose.yml -f docker-compose.monitoring.yml up -d
```

Prometheus is at http://localhost:9090, Alertmanager at http://localhost:9093 and Grafana at http://localhost:3001/grafana/ (user `admin`, password `admin-local` when `GRAFANA_ADMIN_PASSWORD` is empty, which is fine only because the port is bound to 127.0.0.1). A project that is not running shows as DOWN; nothing else depends on it.
