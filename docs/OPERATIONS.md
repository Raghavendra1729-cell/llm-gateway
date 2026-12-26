# Operations

What I look at to know the gateway is fine, how its data is backed up, and what I do when something is wrong. How a version gets onto the VM is in [DEPLOYMENT.md](DEPLOYMENT.md), and the full monitoring design (exporters, dashboards, alert rules and limits) is in [OBSERVABILITY.md](OBSERVABILITY.md). On the VM every command below runs in `/srv/gateway`, and `.env` there has `COMPOSE_FILE` set to the four production files (see the settings table in DEPLOYMENT.md), so a plain `docker compose` means the production stack. Never run the plain dev `docker-compose.yml` on the VM. Running it on a laptop is at the end of this page and in the README.

## Monitoring

Prometheus (15 days or 4 GB of data, bound to 127.0.0.1), Grafana (127.0.0.1), Alertmanager (127.0.0.1), Loki and Alloy for the logs, and the exporters (`blackbox-exporter`, `postgres-exporter`, `redis-exporter`, plus `node-exporter` and `cadvisor` on the VM) run in this project from `docker-compose.monitoring.yml` and, on the VM, `docker-compose.monitoring.prod.yml`. `scripts/deploy.sh` turns them on when `GRAFANA_ADMIN_PASSWORD` is set in `.env`. Prometheus scrapes the gateway at `gateway:8100/metrics` every 15 s, Diablo at `diablo:8200/metrics`, `postgres-exporter`, `redis-exporter`, `blackbox-exporter`, itself, Alertmanager, and on the VM `node-exporter`, `cadvisor` and Caddy (`caddy:9180`). The gateway and Diablo scrapes use bearer tokens read from files (`monitoring/metrics_token`, `monitoring/diablo_token`, both in `.gitignore`). `deploy.sh` writes `metrics_token` from `METRICS_TOKEN` and `monitoring/alertmanager/webhook_url` from `ALERT_WEBHOOK_URL`, makes sure `diablo_token` exists, changes the owner of all three files to uid 65534 (mode stays 600), creates `/srv/backups/metrics` for the backup metric, and restarts Prometheus so it reads them. Diablo's token only opens Diablo's `/metrics`; the admin key is never given to Prometheus.

The prod file also joins Prometheus to the `monitor` network (only Prometheus and Diablo's app are on it), and swaps `monitoring/targets/` for `monitoring/targets.prod/`. When Diablo is on the VM, `deploy.sh` also adds `docker-compose.monitoring.diablo.yml`, which mounts Diablo's `monitoring/alerts.yml` and `monitoring/grafana/dashboards/` from `/srv/diablo` (`DIABLO_DIR`) and adds its targets. So a change to either file in Diablo reaches the VM with Diablo's next deploy and a restart of Prometheus and Grafana; there is no manual copy. The empty `monitoring/grafana/dashboards/diablo/` folder in this repo is only the mount point. A `sasta` scrape job exists for my laptop (`monitoring/targets/sasta.yml`); on the VM `monitoring/targets.prod/sasta.yml` is empty.

I do not keep Prometheus, Grafana or Alertmanager on a public port. Prometheus has no login. To open them from my Mac, tunnel to them:

```
ssh -L 3001:localhost:3001 -L 9090:localhost:9090 -L 9093:localhost:9093 ubuntu@<vm-ip>
```

and open http://localhost:3001/grafana/ (Grafana, user `admin`, password `GRAFANA_ADMIN_PASSWORD`; Grafana only reads that variable on its first start, later changes need `docker compose exec grafana grafana cli admin reset-admin-password ...`), http://localhost:9090 (Prometheus) or http://localhost:9093 (Alertmanager). One dashboard is public at https://gateway-raghav.duckdns.org/grafana, without a login; how that stays limited to that one page is in [OBSERVABILITY.md](OBSERVABILITY.md#the-public-overview). If the page is missing after a deploy, the deploy log has a line that starts with `public dashboard:`; run `GRAFANA_ADMIN_PASSWORD=... scripts/public_dashboard.py` in `/srv/gateway` again.

Logs of both apps are on the **Logs** dashboard in Grafana for 7 days. If Loki is down, `docker compose logs <service>` still has the lines of the containers that run now.

### The dashboards

Three dashboards are provisioned from files in `monitoring/grafana/dashboards/` ("LLM gateway", "Host and containers", and "Availability and latency (SLO)"), plus "Diablo" mounted from Diablo's repo on the VM. Grafana loads them with `allowUiUpdates: false`, so they cannot be edited in the UI; changes go through the JSON files in git and a Grafana restart.

"LLM gateway" (`monitoring/grafana/dashboards/llm-gateway.json`, refresh 15 s) has panels for requests per second by status, alias and provider, errors by alias and provider, gateway added latency p50 and p99, time to first token p50 and p99 by provider, tokens per second, refused per second (429 rate limits only, and all reasons including the 503s), failovers per second, provider up, breaker open, usage slots held and unwritten rows, Redis errors per second, and a "Running version" panel that reads `gateway_build_info`. A "Deploys" annotation marks the moment the version label changes (the query is `gateway_build_info unless gateway_build_info offset 5m`). A collapsed row has optional panels for Sasta Ollama and Diablo; they are empty when those targets are down. [OBSERVABILITY.md](OBSERVABILITY.md#dashboards) describes "Host and containers" and "Availability and latency (SLO)".

### Alerts

Alert rules live in `monitoring/rules/gateway.yml` (gateway app metrics) and `monitoring/rules/infrastructure.yml` (targets, host, containers, Postgres, Redis, public probes and backups), plus Diablo's rules mounted on the VM. CI runs `promtool check config` (with both `monitoring/targets` and `monitoring/targets.prod`), `promtool test rules` on `monitoring/rules/tests/infrastructure_test.yml`, and `amtool check-config` on `monitoring/alertmanager/alertmanager.yml`. [OBSERVABILITY.md](OBSERVABILITY.md#alerts) has the full table of alerts, `for` windows, severities, and Alertmanager inhibit rules.

Alertmanager runs with grouping and inhibit rules, and its root receiver is `none`, so alerts show on the Alertmanager and Prometheus pages and nothing is sent outside the VM. To switch on notifications, set `ALERT_WEBHOOK_URL` in `.env` and change the root receiver to `webhook` in `monitoring/alertmanager/alertmanager.yml`. That is why I also keep the outside check below.

### Outside check

`.github/workflows/uptime.yml` runs every 30 minutes on GitHub. It asks `/health` and `/ready` of both public host names (five tries, 15 s apart) and warns when a certificate expires within 14 days. It needs no secrets and no checkout. GitHub emails me when a run fails. It is committed, but I have not seen a scheduled run, and GitHub pauses scheduled workflows after 60 days without activity in a repository.

### Metrics

`GET /metrics` is Prometheus text. These are all the series, from `app/services/metrics.py`. Labels carry alias, provider, status, limit kind and version only, never a key or a user id.

| Name | Type | Labels | What it tells you |
|---|---|---|---|
| `gateway_requests_total` | counter | `alias`, `provider`, `status` | every chat request that ended. `status` is the usage status: `ok`, `upstream_error`, `upstream_timeout`, `upstream_rejected`, `no_provider_available`, `stream_error`, `client_cancelled`. `provider` is `none` when no provider answered |
| `gateway_added_latency_seconds` | histogram | none | time the gateway itself added to a request |
| `gateway_ttft_seconds` | histogram | `provider` | time to the first chunk with output; for non-streaming, until the whole answer arrived |
| `gateway_tokens_total` | counter | `direction` (`prompt`, `completion`) | tokens served |
| `gateway_rate_limited_total` | counter | `kind` | 429s by `error.code`: `rate_limit_exceeded`, `user_rate_limit_exceeded`, `budget_exceeded`. It does not count the two 503 refusals |
| `gateway_refused_total` | counter | `reason` | every refusal by `error.code`: the three above plus the 503s `limiter_unavailable` and `usage_backlog_full` |
| `gateway_failovers_total` | counter | `from_provider`, `to_provider` | requests moved to the next provider |
| `gateway_provider_up` | gauge | `provider` | 1 when the provider can take traffic |
| `gateway_breaker_open` | gauge | `provider` | 1 when its breaker is open |
| `gateway_usage_slots_held` | gauge | none | requests in flight holding a place for their usage row; 0 when idle |
| `gateway_usage_rows_unwritten` | gauge | none | usage rows queued or being written, not yet in Postgres |
| `gateway_usage_rows_dropped_total` | counter | none | usage rows given up on: Postgres rejected the row, or the error was not a database error. A database that is down is retried and never counted here |
| `gateway_redis_errors_total` | counter | none | Redis calls that failed |
| `gateway_build_info` | gauge | `version` | always 1; the label is the running version (the commit's first 7 characters, from `GIT_SHA`; `dev` for a local build). It is set when `/metrics` is read |

There is no total-latency histogram in the gateway's `/metrics`; Postgres metrics come from `postgres_exporter`. `gateway_rate_limited_total` counts only 429s; the 503 refusals are in `gateway_refused_total`, which I added later, so it has no history before that. They are also on the dashboard's refused page and `/admin/refusals`. The gateway uses its own registry, so there are no Python process metrics.

### Who may read `/metrics`

When `METRICS_TOKEN` is set, the request needs `Authorization: Bearer <token>`; the check is a constant-time compare, and a missing or wrong token gets 401 `invalid_api_key`. When it is empty, `/metrics` answers anyone, and the gateway logs a warning at startup. On the public host name Caddy answers 404 for `/metrics` and anything under it whatever the token, and so does the internal listener `caddy:8081`. So only Prometheus, over the Compose network at `gateway:8100`, reaches it. To check by hand from the VM:

```
docker compose exec gateway python -c "import urllib.request as u; print(u.urlopen('http://localhost:8100/health').status)"
curl -s -o /dev/null -w '%{http_code}\n' https://gateway-raghav.duckdns.org/metrics      # 404
```

Diablo's app shares the `monitor` network with Prometheus, so Diablo (or anyone who gets code running inside it) can open Prometheus's web API at `prometheus:9090`, which has no login. I accepted that. Prometheus holds metrics only, with labels that are alias, provider, status, token direction, refusal reason and error code names (gateway) and tool, result, outcome, reply kind and the build version (Diablo). I read the metric definitions in both repos and none has a key, token, prompt, address or visitor id as a label. The bearer token files are mounted into Prometheus, but its API only shows the file path, not the contents. Prometheus is not started with `--web.enable-lifecycle` or `--web.enable-admin-api` in any Compose file here, so the API is read-only. The other way would have been a proxy in front of Prometheus, or a published host port, which is more to run and more to get wrong than a read-only metrics API on a network with one other container.

### Health and status endpoints

| Endpoint | Auth | For |
|---|---|---|
| `GET /health` | none | The process is up. The Dockerfile and Compose health checks use it. It checks nothing else |
| `GET /ready` | none | 200 only when Redis and Postgres both answer, else 503 with `failed` |
| `GET /v1/status` | none | `version` (the deployed commit's first 7 characters) and the providers with `healthy` and `last_seen` |
| `GET /public/summary`, `/public/timeseries`, `/public/providers`, `/public/requests` | none | read-only numbers for the public example page (demo key only), cached 20 s (10 s for requests); see [`docs/API.md`](API.md#public-no-auth) |

### Running Prometheus and Grafana on a laptop

Both `monitoring/metrics_token` and `monitoring/diablo_token` must exist first (for example `touch monitoring/metrics_token monitoring/diablo_token`; with `METRICS_TOKEN` empty the file can stay empty and the gateway ignores the header, otherwise write it with no trailing newline). On Linux, Prometheus runs as uid 65534 and must be able to read both files. Then start the stack:

```
touch monitoring/metrics_token monitoring/diablo_token
docker compose -f docker-compose.yml -f docker-compose.monitoring.yml up -d
```

If `METRICS_TOKEN` is set in `.env`, write it first (`grep '^METRICS_TOKEN=' .env | cut -d= -f2- | tr -d '\n' > monitoring/metrics_token`). Prometheus is at http://localhost:9090 (`/targets` shows `gateway`, `postgres`, `redis`, `probe`, `loki`, `alloy`, `prometheus` and `alertmanager`), Grafana at http://localhost:3001/grafana/ (user `admin`; if `GRAFANA_ADMIN_PASSWORD` is empty the password is `admin-local`, acceptable only because the port is bound to 127.0.0.1), and Alertmanager at http://localhost:9093. A job whose project is not running (`diablo` or `sasta`) shows DOWN; nothing else depends on it.

## Security scans

Two jobs in `.github/workflows/ci.yml` use the Trivy action (pinned by commit, severity `HIGH,CRITICAL`, `exit-code: "1"`, `ignore-unfixed: true`): `image` scans the exact arm64 image that is about to be pushed, and `trivy-repo` scans the checkout (`scanners: vuln,secret,misconfig`: dependency lockfiles, committed secrets, the Dockerfile). A job fails on a high or critical finding that has a fix; findings without a fix are not reported. The misconfiguration scanner only reads the Dockerfile here, not the Compose files, the Caddyfile or the workflows, so those are not covered by a scan. Nothing scans the mock image.

New CVEs appear without any commit, so `.github/workflows/security-scan.yml` runs every Monday (and on demand from the Actions tab): Trivy on the pushed `ghcr.io/raghavendra1729-cell/llm-gateway:main` image and on the repo, and a report-only scan of the pinned third-party images read from the Compose files (Postgres, Redis, Caddy, Prometheus, Grafana). Those only write a summary, because I cannot fix a CVE in Postgres myself, only see it and bump the pinned tag. A failed scheduled run emails whoever last changed the cron line.

To run the same scans locally (the image scan needs Trivy installed; run the repo scan in a fresh clone, because it also reads an `.env` or `.venv` in the folder):

```
docker compose build gateway
trivy image --severity HIGH,CRITICAL --ignore-unfixed --exit-code 1 gateway-local
docker run --rm -v "$PWD":/repo aquasec/trivy:latest fs --scanners vuln,secret,misconfig \
  --severity HIGH,CRITICAL --ignore-unfixed --exit-code 1 /repo
```

What to do with a finding: if it is in a base image (`python:3.13-slim`, `node:24-alpine`), rebuild or bump the tag; if it is a Python or npm dependency, bump it in `requirements.txt` or `admin-ui/package.json`, run the tests and push; if it cannot be fixed and does not apply to how I use the package, put its id in a `.trivyignore` in the repo root with a reason and a date to review (there is none now because nothing needs one).

## Backups and restore

- **What.** `scripts/backup.sh` dumps the gateway's Postgres with `pg_dump -Fc`, checks the file with `pg_restore --list`, and writes it with mode 600 to `/srv/backups/gateway/gateway-<UTC time>.dump`. After a good dump it also writes `/srv/backups/metrics/backup_gateway.prom` (mode 644, atomic rename) so `node_exporter`'s textfile collector exposes the last dump timestamp and size. Postgres holds the keys, usage rows, refusal counters and provider events. Redis is not backed up: it holds only what can be rebuilt (rate-limit buckets, the key cache, revocation markers, admin login counters). Budgets rebuild from the usage rows on the next request, and a revoked key stays revoked after a Redis loss because `active` is false in Postgres.
- **When.** Cron on the VM at 03:15 for the gateway (03:30 for Diablo); the lines are in `ops/crontab.example`, installed with `crontab ops/crontab.example`. `deploy.sh` also takes a dump tagged `pre-deploy` before a deploy that changes `app/db/migrations`.
- **How long.** Daily dumps are kept 14 days, `pre-deploy` dumps 30. Every run adds a line (UTC time, app, file, OK or FAILED, size or error) to `/srv/backups/backups.log`, and cron's own output goes to `/srv/backups/cron.log`. Cron mails nothing, so I check those files.
- **Where.** On the same VM. If the VM is lost, so are the dumps, unless I have copied them. `scripts/pull-backups.sh` copies them to my Mac (`~/Backups/oracle-vm`, mode 700). It asks the VM for the sha256 of every dump, copies the ones that are missing, and compares every checksum. It never deletes or replaces a local copy, so old dumps stay after the VM prunes them. I run it by hand:

      BACKUP_SSH=<my login>@<host> BACKUP_KEY=~/.ssh/<key> BACKUP_KNOWN_HOSTS=~/.ssh/<file> scripts/pull-backups.sh

  The dumps hold the usage rows and the key hashes, so the folder stays private. `tests/deploy/pull-backups.sh` tests it with a fake `ssh` that runs on the same machine.
- **Restore test.** `scripts/restore-test.sh` restores the newest dump into a throwaway Postgres container of the same image with no network, compares row counts of `api_keys`, `usage_records`, `provider_events` and `refused_requests` with the live database, removes the container, and exits non-zero if something is wrong. A restored table may have fewer rows than live (rows added since the dump) but not more, and must not be empty when live has rows. I ran it on the VM on 2026-12-16 and it passed: `api_keys` 1, `usage_records` 13. The crontab file suggests running it once a month by hand.
- **Restore for real.** Stop the gateway (`docker compose stop gateway`), then `docker compose exec -T postgres pg_restore -U gateway -d gateway --clean --if-exists < /srv/backups/gateway/<file>.dump`, then start it. Try it first on a throwaway database. I have run the restore test, not this full restore into the live database.

## Logs

Every log line is one JSON object on stdout (`docker compose logs gateway`). Fields: `ts` (UTC, milliseconds), `level`, `logger`, `msg`, `request_id`, plus any extra fields of that line. The access log of uvicorn is off; the gateway writes its own line instead.

- **Request id.** The `request_id` field. It is the client's `X-Request-Id` when that is valid, otherwise `req_` plus 12 hex characters. The response carries it back in `X-Request-Id`. Diablo sends its own id to the gateway, so one request can be followed through both services:

  ```
  cd /srv/diablo && docker compose logs diablo | grep <request id>
  cd /srv/gateway && docker compose logs gateway | grep <request id>
  ```

  `GET /admin/requests?client_request_id=<id>` finds the usage row.
- **Chat request line.** `"msg": "chat request"`, logger `gateway.access`, with `gateway_request_id`, `key_prefix`, `alias`, `provider`, `status`, `prompt_tokens`, `completion_tokens`, `failovers`, `ttft_ms`, `total_ms`, `gateway_ms`. Never the key, never the prompt.
- **Admin action line.** `"msg": "admin action"` with `action`, `target` and `client` (the address, see `TRUST_X_FORWARDED_FOR`). Find them with `docker compose logs gateway | grep "admin action"`.
- **Level.** `LOG_LEVEL` (default `INFO`).

The prod file sets the `json-file` driver with `max-size: 10m` and `max-file: 5` on every service (the monitoring files do the same for Prometheus, Grafana, Alertmanager and the exporters), so each container keeps at most about 50 MB of logs and older lines are gone. There is no log collector. The local Compose file alone has no limit.

## TLS

Caddy gets and renews the Let's Encrypt certificates for both host names and keeps them in the `caddydata` volume. They are valid until 2027-03-16 and Caddy renews about 30 days before that. I have not seen a renewal. The outside check above warns 14 days before expiry. If a certificate is not issued, read `docker compose logs caddy`: the name in `SITE_ADDRESS` must resolve to the VM and ports 80 and 443 must be open both in the Oracle security list and in the VM's iptables.

## Memory limits

Every container of this project has a memory limit in the compose files. For the monitoring containers they are in `docker-compose.monitoring*.yml`. For the app side they are in `docker-compose.prod.yml`: gateway 768 MB, Postgres 1 GB, Redis 256 MB, Caddy 256 MB, about ten times what each used on the VM on 2026-12-22 (55, 32, 5 and 19 MiB). The VM has 12 GB and two apps on it, and without a limit one container with a leak takes memory from all the others before the kernel picks something to kill. With a limit only that container is killed, `restart: unless-stopped` starts it again, and `ContainerOutOfMemory` fires. From 2026-12-22 to 2026-12-26 the highest working sets on the VM were gateway 75 MB, Postgres 34 MB, Redis 9 MB, Caddy 27 MB, Prometheus 156 MB, Grafana 69 MB and cAdvisor 61 MB, and at least 8.6 GB of the 12 GB stayed available. `ContainerMemoryNearLimit` warns at 90% before that. Redis is the exception: `maxmemory` is 192 MB with `allkeys-lru`, so it drops the keys used least recently before the container limit is reached, and `RedisMemoryHigh` warns at 128 MB. Dropping one is safe: a missing rate-limit bucket starts full again, a budget is counted again from the usage rows, and a key is read again from Postgres. It also writes no dump (`--save ""`), because a dump taken at the limit would be loaded again on restart, so after a restart it starts empty.

## Disk and pruning

`deploy.sh` keeps the newest three images of the gateway repository plus the ones a rollback would use, then prunes dangling layers. Dumps are pruned by `backup.sh`. Container logs are capped as above. Usage rows are about 200 bytes each. When the disk fills anyway: `df -h`, `docker system df`, `docker images`, and remove what is old. The last check showed 12 GB used of 48 GB.

## Admin dashboard

The dashboard is a React app in `admin-ui/`, served by the gateway at `/dashboard`: the public example page at `/dashboard/` and the admin pages at `/dashboard/admin`, which ask for the `ADMIN_KEY` on the login screen and keep it in memory only, so a reload logs you out. What to look at when something seems wrong:

- The dot in the top bar. "Reconnecting" means the dashboard cannot reach `/admin`; the numbers on screen are from the time it shows, and they dim after 15 seconds.
- The provider lanes on the overview. A provider shows "Down" when its health check fails, "Breaker open" after repeated errors, and "Probing" while the breaker lets a test request through. Hugging Face has no health URL, so its state comes from traffic: "No traffic yet" before its first answer, "Up" while it answered in the last 10 minutes, "No recent traffic" after that. The providers page has the same state with a list of events and their times.
- A request id from a client's `X-Request-Id` can be pasted into the filter on the requests page. Each request also has its own link, `/dashboard/admin/requests/<gateway request id>`.

The image holds a built copy of the dashboard, so after changing `admin-ui/` the image has to be rebuilt before `/dashboard` shows the change. For development, with the gateway running on 8100: `cd admin-ui && npm ci && npm run dev`, then open http://localhost:5174/dashboard/ (Vite forwards `/admin`, `/public` and `/v1` to port 8100).

## When something is wrong

| Symptom | Check | Fix |
|---|---|---|
| Site does not load | `curl -I https://gateway-raghav.duckdns.org/health`; `docker compose ps`; `docker compose logs --tail 100 gateway` | If the gateway is restarting, read the log. If Caddy is down, `docker compose logs caddy` |
| A deploy run is red | The run's log; `ssh ... status`; `/srv/deploy/deploys.log` | Exit 1 means it already rolled back. Fix the cause and push again. Exit 3 means refused with nothing touched: read the message (pull failed, wrong image, older commit). Exit 2: see "If a rollback fails" in [DEPLOYMENT.md](DEPLOYMENT.md#deploy-and-roll-back-by-hand) |
| The new version passed the checks but is wrong | `/v1/status` version, the dashboards | `ssh ... rollback`, or run **deploy** with `action` = `rollback` from the Actions tab. Code only: if the last deploy changed the database, restore the pre-deploy dump as well |
| `/ready` says redis | `docker compose logs redis` | If Redis is stopped (connection refused), requests still work at up to `FALLBACK_RPM` (10) per key per process and the key's tpm still applies; the daily budget is not checked in this mode. If Redis is up but not answering, requests get 503 `limiter_unavailable` until it answers again. `docker compose restart redis`. Budgets rebuild from Postgres usage rows on the next request |
| `/ready` says postgres | `docker compose logs postgres` | Requests are still served while the usage queue has room (`USAGE_BUFFER_MAX`); rows are written when Postgres returns. When the queue is full new requests get 503 `usage_backlog_full`. Keys that are not in the Redis key cache cannot be checked while Postgres is down. `docker compose restart postgres` |
| A provider is down | `/v1/status`, `GET /admin/providers` | Nothing to do: the health check skips it. To take one out by hand: `POST /admin/providers/<name>/disable` |
| Every provider for an alias is down | `/admin/providers` and the provider itself | Clients get 503 `no_provider_available` with `Retry-After`. On the VM that means the Hugging Face router or the token. Diablo's chat then answers `model_unavailable` |
| HF answers 401, 402 or 403 | `docker compose logs gateway \| grep "rejected our credentials"` | The token is wrong or the account is out of credit. Requests fail over (there is no other provider on the VM, so clients get an error) and `hf` stays down until I enable it again, because a good health ping does not bring it back. Fix the token or the credit, then `POST /admin/providers/hf/enable` or restart the gateway |
| HF budget used up | The key's `tokens_used_today` | Clients of that key get 429 `budget_exceeded` until UTC midnight. Raise the key's `daily_tokens` with `PATCH /admin/keys/<id>` only if the spend is expected |
| 503 `usage_backlog_full` with Postgres up | `gateway_usage_slots_held` in `/metrics` | The gateway is overloaded, or a slot leaked. It should drop to 0 when no requests are running; if it stays above 0, restart the gateway and write down what happened |
| A gateway key leaked | | `PATCH /admin/keys/<id>` with `{"active": false}`. It stops working at once |
| Admin key leaked | | Change `ADMIN_KEY` in `.env` and `docker compose up -d gateway`. The old one stops working on restart |
| HF token leaked | | Revoke it on Hugging Face, put the new one in `.env`, `docker compose up -d gateway` |
| Dashboard says too many attempts | `docker compose logs gateway \| grep "admin action"` shows what was changed and from where | 10 wrong admin keys came from this address. Wait the time it shows, or `docker compose exec redis redis-cli -a <REDIS_PASSWORD> del rl:admin:<address>`. If nobody here typed a wrong key, someone at this address is guessing |
| Certificate not issued | `docker compose logs caddy` | See "TLS" |
| Prometheus shows the gateway target down | Prometheus page, Status, Targets; `monitoring/metrics_token` | The file must match `METRICS_TOKEN` and be readable by user 65534. Run a deploy (it rewrites it), or fix the owner and restart Prometheus |
| Prometheus shows the Diablo target down | `/srv/gateway/monitoring/diablo_token` | The token file is written by Diablo's deploy and must match its `METRICS_TOKEN`. Run a Diablo deploy, or fix the file's owner and restart Prometheus |
| `docker compose up` started the wrong stack | `docker compose ps` shows the mock containers, or no Caddy | `COMPOSE_FILE` must be in `/srv/gateway/.env`. Stop the wrong stack |
| Disk full | `df -h`, `docker system df` | See "Disk and pruning" |

## Rebuilding the VM from scratch

1. Create the VM and point both host names at it, then follow "Set up the VM from nothing" in [DEPLOYMENT.md](DEPLOYMENT.md#set-up-the-vm-from-nothing). The gateway comes first because it owns Caddy and the shared networks; then Diablo's own `scripts/vm-setup.sh`.
2. Put `.env` back. The secrets are not in git; the file on the old VM is the only copy unless I saved it elsewhere. Install `vm-deploy` and the deploy keys.
3. Deploy by hand with an image from ghcr.io.
4. If I have a copy of a dump, restore it into the new Postgres (the restore command above). Without a copy, the gateway starts with an empty database and I have to create new keys with `scripts/seed_key.py` and give Diablo its new key.
5. Install the cron lines, then check `/health`, `/ready` and `/v1/status` on the public host name.

I have not rebuilt the VM from nothing as a drill; this is what the scripts do, in order.

## Running it on a laptop, and connected to the other projects

The README has the quick start. A few more things I use when developing.

**Without Docker for the gateway itself.** Keep Postgres, Redis and the mocks in Compose and run the app from a virtualenv:

```
docker compose up -d postgres redis mock mock-b
python3.13 -m venv .venv && source .venv/bin/activate && pip install -r requirements-dev.txt
uvicorn app.main:create_app --factory --port 8100
```

Outside Docker, set `SASTA_URL=http://localhost:8000` in `.env`, because `host.docker.internal` only works from inside a container. Stopping the Compose stack: Compose waits up to 30 s for the gateway; open streams are cut after 10 s, their rows are written and the usage queue is flushed before it exits. Rows still in memory are lost if the process is killed. Postgres data lives in the `pgdata` volume; `docker compose down -v` deletes it.

**All three projects on the laptop.** The wiring is config only.

| Piece | Address |
|---|---|
| Gateway | `http://localhost:8100/v1` |
| Sasta Ollama | `http://localhost:8000/v1` on the Mac, `http://host.docker.internal:8000` from inside Compose |
| Alias `small` | Sasta when its health check passes, else Hugging Face if `HF_TOKEN` is set, else 503 |
| Alias `main` | Hugging Face if `HF_TOKEN` is set, else Sasta when its health check passes, else 503 |

1. Start Sasta Ollama on the Mac (its own repo). Its health URL is `http://localhost:8000/health`.
2. In the gateway's `.env`, leave `SASTA_URL` empty when the gateway runs in Compose (the default is `host.docker.internal:8000`). If Sasta checks a shared secret, put the same value in `SASTA_SHARED_SECRET`; the gateway sends it as `X-Shared-Secret` on requests and health checks.
3. `docker compose up -d`. Within a few seconds `curl localhost:8100/v1/status` shows `sasta` with `"healthy": true`.
4. Create Diablo's key, with a per-visitor limit: `docker compose exec gateway python -m scripts.seed_key --name diablo-local --rpm 60 --tpm 20000 --daily 300000 --user-rpm 10`.
5. In Diablo's config set the base URL to `http://localhost:8100/v1` and the API key to the printed key. Diablo's chat turns use `main`, so with `HF_TOKEN` set every one of them tries Hugging Face first and spends credit. It sends the OpenAI `user` field with a hashed visitor id and an `X-Request-Id`.

What Diablo sees when a limit is hit: HTTP 429 with `Retry-After` and one of `rate_limit_exceeded` (the key's requests or tokens per minute), `user_rate_limit_exceeded` (this visitor's requests per minute inside the key) or `budget_exceeded` (the key's daily token budget).

## Local ports and settings

Without a `.env`, or with `ADMIN_KEY` left empty, the stack still starts but every `/admin` call gets 503 `admin_disabled`, so the dashboard cannot log in. For the example-traffic button on the public page, make a key with `POST /admin/keys` and put it after `DEMO_KEY=` in `.env`.

The tests need Python 3.13 and Node 24 (what CI and the Dockerfile use), the load tests need k6, and `main` and `small` only give real answers when Sasta Ollama runs on port 8000 (its own repo) or `HF_TOKEN` is set.

Ports: gateway 8100, Postgres 5433, Redis 6380, mocks 9100 and 9101. If one is taken, `GATEWAY_PORT`, `POSTGRES_PORT`, `REDIS_PORT`, `MOCK_PORT` and `MOCK_B_PORT` change the host ports. All of them listen on 127.0.0.1 only; `GATEWAY_BIND=0.0.0.0` in `.env` opens the gateway port to other machines. `POSTGRES_PASSWORD` and `REDIS_PASSWORD` can stay empty on a laptop: Postgres then uses the password `gateway` and Redis has none. For a public host there is `docker-compose.prod.yml`, which refuses to start without both passwords and `SITE_ADDRESS`, adds Caddy for HTTPS and publishes nothing else; [DEPLOYMENT.md](DEPLOYMENT.md) has the steps.

## How it connects to Diablo and Sasta Ollama

My other two projects both call a model: Diablo (a chat agent over my GitHub repos) and Sasta Ollama (my own small model server). Diablo calls the gateway, and the gateway calls Sasta Ollama or Hugging Face. Diablo calls the gateway at `http://localhost:8100/v1` with a `gw_` key (its `GATEWAY_URL` and `GATEWAY_KEY`). The gateway has Sasta Ollama, a local MLX server on port 8000, as the provider `sasta`. From inside Compose it reaches it at `host.docker.internal:8000`; `SASTA_URL` and `SASTA_SHARED_SECRET` in `.env` change that.

Diablo sends the alias `main` for its chat turns and `small` for one short email-cleanup call.

Hugging Face is set up as the provider `hf` but is switched off while `HF_TOKEN` is empty. `main` is hf first, then sasta; `small` is sasta first, then hf. Without a token both reach `sasta`. A request with `response_format` to `small` skips `sasta` because it is flagged as not supporting it, and gets 503 `no_provider_available` when no other provider can serve it. The connect steps for running all three on a laptop are in the section above. On the VM, Diablo reaches the gateway through Caddy's internal listener and only the Hugging Face router is a provider; [ARCHITECTURE.md](ARCHITECTURE.md#where-it-runs) has the picture.

## Switching on Hugging Face

The `hf` provider talks to the Hugging Face router (`https://router.huggingface.co/v1`, OpenAI format). It is skipped while `HF_TOKEN` is empty, and the repo has no token: `HF_TOKEN` is empty in `.env.example` and `.env` is not committed. The requests screenshot in the README (2026-12-15, with my own token in `.env`) shows `main` requests from Diablo's key answered by `hf` with status ok. That screenshot is the only record of real answers in the repo; no file in `loadtest/results/` covers Hugging Face, so I give no numbers for it. The automated tests never call the real service; they test the whole path against a local stand-in (`tests/integration/test_hf_path.py`): the bearer token, the model ids, streaming with usage in the last chunk, `response_format`, and the error codes.

1. Make a fine-grained token on huggingface.co with the "Make calls to Inference Providers" permission.
2. Put it in `.env`: `HF_TOKEN=hf_...`. Leave `HF_URL` empty (it is only for tests or a dedicated endpoint).
3. Restart the gateway so it reads the new env: `docker compose up -d gateway`.
4. `curl -s localhost:8100/v1/status` should now show `hf` with `"healthy": true` (before, it was `false` because the provider was unconfigured).
5. Send one request with `"model": "main"`. If `x-gateway-provider: hf` comes back, it answered. `main` is `MiniMaxAI/MiniMax-M3` and `small` falls back to `Qwen/Qwen3-Next-80B-A3B-Instruct` when Sasta is down. Both ids were on the router's public model list on 2026-12-14.

If the token is wrong (401 or 403) or the account is out of credit (402), the request still succeeds from the next provider with `x-gateway-failovers: 1`, `hf` is marked down, and `docker compose logs gateway` shows "provider rejected our credentials". Fix the token and run step 3 again. A 404 fails over and logs "provider does not know our model or url". I have not seen what the router sends for a model it does not serve; if that is a 400, it goes back to the caller as `upstream_rejected`, so check the ids against the router's model list first. A 429 fails over without counting against the breaker, and 5xx errors open the breaker after `BREAKER_FAILURES` of them.

Every `main` request goes to Hugging Face first, so it spends credit. Diablo calls `main`, so once `HF_TOKEN` is set every Diablo turn tries Hugging Face first.
