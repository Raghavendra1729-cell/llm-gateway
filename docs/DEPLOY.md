# Deploy and monitor

One document for putting the gateway on a public host and watching it. Running it on a laptop, connecting it to the other two projects, and fixing things are in [`RUNBOOK.md`](RUNBOOK.md).

Nothing is deployed. What exists and has been run locally: the Dockerfile and the Compose file. What exists but has not run, because the repo has not been pushed: the GitHub Actions workflow (`.github/workflows/ci.yml`). `docker-compose.prod.yml` was checked with `docker compose config` only, not on a host.

For a real host I would use one small VM running this same Compose file plus Caddy in front for HTTPS.

## 1. Before you deploy

Checklist. Do all of it before the first `up`.

- [ ] `ADMIN_KEY`: the dashboard has one login, this key. It must be at least 32 characters, or the admin API stays off (503 `admin_disabled`) and the gateway logs `admin API off` at startup. Generate it:

      python3 -c "import secrets; print(secrets.token_urlsafe(32))"

- [ ] `METRICS_TOKEN`: same command. When it is empty, `/metrics` is open and the gateway logs a warning at startup.
- [ ] `POSTGRES_PASSWORD` and `REDIS_PASSWORD`: letters and digits only, because they are put into the connection URLs. `openssl rand -hex 24` works. `docker-compose.prod.yml` refuses to start without both. Postgres only reads its password when the data volume is first created, so set it before the first start.
- [ ] `KEY_CACHE_SECRET`: signs the names of cached key records in Redis. If it is empty, each process makes a random one, which is fine for one process. Set it (same command) when more than one gateway process shares one Redis, so they find each other's entries and revocation markers.
- [ ] `HF_TOKEN`: only if Hugging Face should be on. Without it the `hf` provider is unconfigured and skipped.
- [ ] `TRUST_X_FORWARDED_FOR=true` once Caddy is in front, `false` otherwise (the reason is in "Deploying with the dashboard" below).
- [ ] HTTPS only. Do not publish port 8100 to the internet, only Caddy's 443 (and 80 for the certificate).
- [ ] `.env` has mode 600. The file is never committed.

Ports. With `docker-compose.prod.yml` the host publishes nothing: Postgres, Redis, the gateway and the mocks have no `ports:`. Only Caddy publishes 80 and 443. Open 22 from my IP only. Without the prod file (the local file alone) everything is published on 127.0.0.1 only, and `GATEWAY_BIND=0.0.0.0` opens the gateway port to the network.

What `docker-compose.prod.yml` changes: it refuses to start until `.env` has `POSTGRES_PASSWORD` and `REDIS_PASSWORD`, publishes no port on the host (so no `ports:` line has to be removed by hand), drops the `host.docker.internal` entry, and leaves the mocks out (they only start with `--profile mocks`). It also removes the gateway's wait for the mocks.

## 2. Image scan with Trivy

What CI does. The `image` job in `.github/workflows/ci.yml` runs `docker build -t gateway:ci .` and then the Trivy action (pinned by commit, v0.28.0) on `gateway:ci`. It uses severity `HIGH,CRITICAL`, `exit-code: "1"` and `ignore-unfixed: true`. So the job fails on a high or critical finding that has a fix available; findings without a fix are not reported. It scans the gateway image only: not the mock image, not the repo files, not the Compose file. There is no `.trivyignore` in the repo yet. CI has not run, because the repo is not pushed.

Run the same scan locally (install Trivy first; it is not a Python dependency):

    docker compose build gateway
    trivy image --severity HIGH,CRITICAL --ignore-unfixed --exit-code 1 gateway-local   # the name the compose file builds
    trivy fs .          # dependencies: requirements.txt, admin-ui/package-lock.json
    trivy config .      # Dockerfile and the Compose files

`trivy image gateway-local` without flags shows every severity, including findings without a fix. Use that to see what is coming.

What to do with a finding:

1. If it is in the base image (`python:3.13-slim`, `node:24-alpine`, `postgres:16-alpine`, `redis:7-alpine`), rebuild with `--pull` to get the newest tag, or bump the tag.
2. If it is a Python or npm dependency, bump it in `requirements.txt` or `admin-ui/package.json`, run the tests, and rebuild.
3. If it cannot be fixed and does not apply to how I use the package, record an accepted risk. `.trivyignore` is not in the repo yet. Create it in the repo root, one id per line, with a reason and a date:

       # 2026-12-15: reachable only through X, we do not use it. Review by 2027-03-15.
       CVE-2026-00000

   Trivy reads `.trivyignore` from the working directory on its own. The CI action does too, because it runs in the checkout. Put the date to review next to each line, and remove the line when the fix ships.

## 3. Metrics endpoint

`GET /metrics` returns Prometheus text. These are all the series, from `app/services/metrics.py`. Labels carry alias, provider, status and limit kind only, never a key or a user id.

| Name | Type | Labels | What it tells you |
|---|---|---|---|
| `gateway_requests_total` | counter | `alias`, `provider`, `status` | every chat request that ended. `status` is the usage status: `ok`, `upstream_error`, `upstream_timeout`, `upstream_rejected`, `no_provider_available`, `stream_error`, `client_cancelled`. `provider` is `none` when no provider answered |
| `gateway_added_latency_seconds` | histogram | none | time the gateway itself added to a request |
| `gateway_ttft_seconds` | histogram | `provider` | time to the first chunk with output; for non-streaming, until the whole answer arrived |
| `gateway_tokens_total` | counter | `direction` (`prompt`, `completion`) | tokens served |
| `gateway_rate_limited_total` | counter | `kind` | 429s by `error.code`: `rate_limit_exceeded`, `user_rate_limit_exceeded`, `budget_exceeded`. It does not count the two 503 refusals |
| `gateway_failovers_total` | counter | `from_provider`, `to_provider` | requests moved to the next provider |
| `gateway_provider_up` | gauge | `provider` | 1 when the provider can take traffic |
| `gateway_breaker_open` | gauge | `provider` | 1 when its breaker is open |
| `gateway_usage_slots_held` | gauge | none | requests in flight holding a place for their usage row; 0 when idle |
| `gateway_usage_rows_unwritten` | gauge | none | usage rows queued or being written, not yet in Postgres |
| `gateway_redis_errors_total` | counter | none | Redis calls that failed |

There is no total-latency histogram and no Postgres metric. `limiter_unavailable` and `usage_backlog_full` refusals are in the dashboard's refused page and `/admin/refusals`, not in `/metrics`.

Protection: when `METRICS_TOKEN` is set, the request needs `Authorization: Bearer <token>`; the check is a constant-time compare, and a missing or wrong token gets 401 `invalid_api_key`. When it is empty, `/metrics` answers anyone, and the gateway logs a warning at startup. Check it works:

    curl -s -o /dev/null -w '%{http_code}\n' http://gateway:8100/metrics                                 # 401 when the token is set
    curl -s -H "Authorization: Bearer $(cat prometheus/metrics_token)" http://gateway:8100/metrics | head -3

(Run these from a container on the Compose network, since the prod file publishes no port; for example `docker compose exec gateway python -c ...` or from the Prometheus container.)

The proxy should not expose `/metrics`: it shows traffic volume, provider names and failure patterns, and the token is the only thing between that and the internet. Prometheus reaches it inside the Compose network at `gateway:8100`, so the public side does not need it. The Caddyfile below answers 404 for it.

## 4. Prometheus

Not in the repo yet: there is no `prometheus.yml`, no Prometheus service and no alert rules. Everything below is to be added. I would keep them in a `monitoring/` folder next to the Compose files.

`monitoring/prometheus.yml`:

```yaml
global:
  scrape_interval: 15s
  evaluation_interval: 15s

rule_files:
  - /etc/prometheus/alerts.yml

scrape_configs:
  - job_name: gateway
    metrics_path: /metrics
    scrape_interval: 15s
    authorization:
      type: Bearer
      credentials_file: /etc/prometheus/metrics_token
    static_configs:
      - targets: ["gateway:8100"]
```

Create the token file from `.env` without printing it (no trailing newline, mode 600):

    mkdir -p monitoring
    grep '^METRICS_TOKEN=' .env | cut -d= -f2- | tr -d '\n' > monitoring/metrics_token
    chmod 600 monitoring/metrics_token

Add `monitoring/metrics_token` to `.gitignore`. It is not there yet.

`docker-compose.monitoring.yml`, a Compose override (not in the repo yet):

```yaml
services:
  prometheus:
    image: prom/prometheus:v2.55.1
    restart: unless-stopped
    volumes:
      - ./monitoring/prometheus.yml:/etc/prometheus/prometheus.yml:ro
      - ./monitoring/alerts.yml:/etc/prometheus/alerts.yml:ro
      - ./monitoring/metrics_token:/etc/prometheus/metrics_token:ro
      - promdata:/prometheus
    ports: ["127.0.0.1:9090:9090"]
    depends_on: [gateway]

volumes:
  promdata:
```

Start it with all three files:

    docker compose -f docker-compose.yml -f docker-compose.prod.yml -f docker-compose.monitoring.yml up -d prometheus

The tag is the one I would start with; check that it still exists and bump it when Trivy says so. Prometheus is on 127.0.0.1:9090 only. I reach it from my laptop with `ssh -L 9090:127.0.0.1:9090 <host>`. Check Status, Targets: `gateway` should be UP.

`monitoring/alerts.yml`. Every metric name below exists in section 3. `alertmanager` is not set up, so these only show on the Prometheus Alerts page until something sends them out:

```yaml
groups:
  - name: gateway
    rules:
      - alert: GatewayDown
        expr: up{job="gateway"} == 0
        for: 1m
        annotations:
          summary: Prometheus cannot scrape the gateway (down, wrong token, or network).

      - alert: ProviderDown
        expr: gateway_provider_up == 0
        for: 2m
        annotations:
          summary: "{{ $labels.provider }} is not taking traffic. Aliases that need it fail over or return 503."

      - alert: BreakerOpen
        expr: gateway_breaker_open == 1
        for: 1m
        annotations:
          summary: "Breaker open for {{ $labels.provider }}: repeated errors, requests skip it."

      - alert: ErrorRate
        expr: |
          sum(rate(gateway_requests_total{status!~"ok|client_cancelled"}[5m]))
            / sum(rate(gateway_requests_total[5m])) > 0.05
        for: 5m
        annotations:
          summary: More than 5% of finished requests ended in an error status.

      - alert: RefusalRate
        expr: sum(rate(gateway_rate_limited_total[5m])) > 1
        for: 10m
        annotations:
          summary: Callers are being refused by limits or budget; a client may be misbehaving or a limit is too low.

      - alert: RedisErrors
        expr: rate(gateway_redis_errors_total[5m]) > 0
        for: 2m
        annotations:
          summary: Redis calls are failing. Limits run in fallback mode or requests get 503 limiter_unavailable.

      - alert: UsageBacklog
        expr: gateway_usage_rows_unwritten > 0.8 * 1000
        for: 2m
        annotations:
          summary: Usage rows are not reaching Postgres. Near USAGE_BUFFER_MAX (1000 by default) new requests get 503 usage_backlog_full. Change 1000 if USAGE_BUFFER_MAX changes.
```

There is no direct Postgres metric. A Postgres outage shows up as `UsageBacklog`; `GET /ready` names it too.

## 5. Grafana

Not in the repo yet, and no dashboard JSON ships in the repo. I build the panels by hand and then export the dashboard JSON into `monitoring/` if I want to keep it.

Add to `docker-compose.monitoring.yml`:

```yaml
  grafana:
    image: grafana/grafana:11.3.1
    restart: unless-stopped
    environment:
      GF_SECURITY_ADMIN_PASSWORD: ${GRAFANA_PASSWORD:?set GRAFANA_PASSWORD in .env}
      GF_USERS_ALLOW_SIGN_UP: "false"
    volumes:
      - grafanadata:/var/lib/grafana
    ports: ["127.0.0.1:3000:3000"]
    depends_on: [prometheus]
```

and under `volumes:` add `grafanadata:`. Put `GRAFANA_PASSWORD` in `.env` (letters and digits). Reach it with `ssh -L 3000:127.0.0.1:3000 <host>` and open `http://localhost:3000`.

Data source: Connections, Data sources, Add, Prometheus, URL `http://prometheus:9090`, Save and test.

Grafana and Prometheus must not be published to the internet. Both are bound to 127.0.0.1 above. Prometheus has no login at all. If I ever want Grafana reachable from anywhere, it goes behind Caddy with its own login, never as a published port.

Panels, with the PromQL for each:

1. Requests per second by status: `sum by (status) (rate(gateway_requests_total[5m]))`
2. Requests per second by provider: `sum by (provider) (rate(gateway_requests_total[5m]))`
3. Time to first token, p50 and p99 by provider: `histogram_quantile(0.5, sum by (le, provider) (rate(gateway_ttft_seconds_bucket[5m])))` and the same with `0.99`. This is the only latency histogram that includes the provider; there is no total-latency histogram.
4. Gateway overhead p50 and p99: `histogram_quantile(0.99, sum by (le) (rate(gateway_added_latency_seconds_bucket[5m])))` and `0.5`
5. Failovers per minute: `sum by (from_provider, to_provider) (rate(gateway_failovers_total[5m])) * 60`
6. Provider health (state timeline or stat): `gateway_provider_up` and `gateway_breaker_open`
7. Refusals by reason: `sum by (kind) (rate(gateway_rate_limited_total[5m]))`
8. Token usage per minute: `sum by (direction) (rate(gateway_tokens_total[5m])) * 60`

Extra if there is room: `gateway_usage_rows_unwritten` and `gateway_usage_slots_held` on one panel, and `rate(gateway_redis_errors_total[5m])`.

## 6. Deploy steps

1. Create the VM (I want to do this with Terraform; not written yet). Open ports 80 and 443, and 22 from my IP only. Postgres and Redis stay on the Compose network and are not published to the host.
2. Clone the repo on the VM. The Compose file builds the images from the source (`gateway-local`, `gateway-mock`) and nothing is pushed to a registry, so the two Compose files alone are not enough. Add a `.env` (mode 600) with `ADMIN_KEY`, `METRICS_TOKEN`, `HF_TOKEN`, `POSTGRES_PASSWORD` and `REDIS_PASSWORD`, set `TRUST_X_FORWARDED_FOR=true`, and `KEY_CACHE_SECRET` if more than one gateway process will run. Section 1 says how to make each.
3. Put Caddy in front. The Compose files have no Caddy service yet. `docker-compose.prod.yml` publishes no port, so Caddy has to run as a container on the same Compose network, where the name `gateway` resolves. It gets a certificate on its own. This Caddyfile keeps `/metrics` off the internet while passing `/v1`, `/admin` and `/dashboard` (the dashboard is meant to be reached from anywhere; see "Deploying with the dashboard" below):

       gateway.example.com {
           respond /metrics 404
           reverse_proxy gateway:8100
       }

   Not in the repo yet. Add a `caddy` service to the override file, for example:

       caddy:
         image: caddy:2
         restart: unless-stopped
         ports: ["80:80", "443:443"]
         volumes:
           - ./Caddyfile:/etc/caddy/Caddyfile:ro
           - caddydata:/data
         depends_on: [gateway]

   with `caddydata:` under `volumes:`. The DNS name must point at the VM before the first start, or the certificate fails.
4. Start it:

       docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build

   Add `-f docker-compose.monitoring.yml` (the override file with Prometheus, Grafana and Caddy) once it exists.
5. Smoke test, below.

To check the Compose files without starting anything: `docker compose -f docker-compose.yml -f docker-compose.prod.yml config -q` (it fails when a password is missing from `.env`).

### Smoke test

    curl https://<host>/health                      # {"status": "ok"}
    curl https://<host>/ready                       # 200 only when Redis and Postgres both answer
    curl https://<host>/v1/status                   # providers, healthy, last seen
    curl -i https://<host>/metrics                  # 404 through Caddy
    docker compose logs gateway | grep "admin API"  # "admin API on", trust_x_forwarded_for as expected
    docker compose ps                               # gateway "healthy"

Then one request. The mocks only start with `--profile mocks`, so either start them for this check (`docker compose -f docker-compose.yml -f docker-compose.prod.yml --profile mocks up -d`) and use alias `mock`, or use a real alias with `HF_TOKEN` set. Create a key and send:

    docker compose exec gateway python -m scripts.seed_key --name smoke --rpm 60 --tpm 20000 --daily 300000
    curl https://<host>/v1/chat/completions \
      -H "Authorization: Bearer <key>" -H "Content-Type: application/json" \
      -d '{"model": "mock", "messages": [{"role": "user", "content": "hi"}]}'

Then open `https://<host>/dashboard`, log in with `ADMIN_KEY`, and check the request shows on the requests page. Turn the smoke key off afterwards with `PATCH /admin/keys/<id>` and `{"active": false}`, and stop the mocks if they should not run.

### Deploying with the dashboard

The dashboard has one login: the `ADMIN_KEY`. To put it on a public host:

1. Generate a long random key and put it in `.env` (mode 600), as in section 1. Anything shorter than 32 characters turns the admin API off.
2. Serve it over HTTPS only. The key travels in a header on every admin call, so plain HTTP would show it to anyone on the path. Caddy (above) gets a certificate on its own; do not publish port 8100 to the internet, only Caddy's 443.
3. Set `TRUST_X_FORWARDED_FOR=true`, because failed logins are limited per client address and behind Caddy every request comes from Caddy's address: with it off, all visitors share one bucket and anyone can lock the dashboard. Leave it `false` when nothing sits in front: then the header is ignored, otherwise any caller could send a new address with every guess. Caddy replaces the header with the address it saw, and the gateway reads only the last entry.
4. After the `up -d` above, check `docker compose logs gateway | grep "admin API"` says `admin API on` with `trust_x_forwarded_for` as expected.

After 10 wrong keys from one address, every admin call from it gets 429, even with the right key, until attempts refill (one per minute, so at most 10 minutes after the wrong keys stop). The dashboard shows how long to wait. This is a trade-off I accept: someone on the same network as me can lock me out for that long. The long random key is what really protects the dashboard; the limit is a second layer. If I am locked out and cannot wait: `docker compose exec redis redis-cli del rl:admin:<my address>`. When `REDIS_PASSWORD` is set, Redis refuses that without the password: `docker compose exec redis redis-cli -a <password> del rl:admin:<my address>`. To keep the dashboard off the internet entirely, add `@admin path /admin* /dashboard*` and `respond @admin 404` for every address except mine (`not remote_ip <my ip>`) to the Caddyfile; I do not, because I log in from different networks.

### Rollback

Roll back by checking out the previous commit and running the same `up -d --build` command again. The images have no version tags, so there is no older image to pull; the rebuild is the rollback. Code only: the schema is not rolled back, and I have not written down any migration that needs it. If the last deploy changed the database, restore the dump from the backup below as well. Not in the repo yet: tagging images. The cheap step is to add `image: gateway-local:<git sha>` through the override and build with that, so the previous image stays on the host.

### Backups

Postgres holds keys and usage rows. The data is in the `pgdata` volume. Dump it (the service is `postgres`, user and database are both `gateway`):

    docker compose exec -T postgres pg_dump -U gateway -d gateway --format=custom > gateway-$(date +%F).dump

`-T` keeps the terminal out of the dump. No password is needed because the command runs inside the container. Copy the file off the VM. Restore into an empty database:

    docker compose exec -T postgres pg_restore -U gateway -d gateway --clean --if-exists < gateway-2026-12-15.dump

A scheduled dump is not in the repo yet. The line for the VM's crontab, from the repo folder:

    15 3 * * * cd /srv/gateway && docker compose -f docker-compose.yml -f docker-compose.prod.yml exec -T postgres pg_dump -U gateway -d gateway --format=custom > /var/backups/gateway-$(date +\%F).dump

I have not tested a restore yet. Do that once before relying on it.

Redis needs no backup. It holds only things that can be rebuilt: rate-limit buckets, the key cache (TTL `KEY_CACHE_TTL_S`), revocation markers and the admin login counters. Budgets rebuild from Postgres usage rows on the next request. A revoked key stays revoked after a Redis loss, because `active` is false in Postgres.

### Logs

Every log line is one JSON object on stdout (`docker compose logs gateway`). Fields: `ts` (UTC, milliseconds), `level`, `logger`, `msg`, `request_id`, plus any extra fields of that line. The access log of uvicorn is off; the gateway writes its own line instead.

- Request id: the `request_id` field. It is the client's `X-Request-Id` when that is valid, otherwise `req_` plus 12 hex characters. The response carries it back in `X-Request-Id`. Follow one request with `docker compose logs gateway | grep req_7f3a`.
- Chat request line: `"msg": "chat request"`, logger `gateway.access`, with `gateway_request_id`, `key_prefix`, `alias`, `provider`, `status`, `prompt_tokens`, `completion_tokens`, `failovers`, `ttft_ms`, `total_ms`, `gateway_ms`. Never the key, never the prompt.
- Admin action line: `"msg": "admin action"` with `action`, `target` and `client` (the address, see `TRUST_X_FORWARDED_FOR`). Find them with `docker compose logs gateway | grep "admin action"`.
- Level: `LOG_LEVEL` (default `INFO`).

Docker keeps these logs in its default driver without a size limit. Not in the repo yet: log rotation. Add to the gateway service in the override file:

    logging:
      driver: json-file
      options: {max-size: "10m", max-file: "5"}

### What is not built yet

- The VM and its Terraform.
- A Caddy service and Caddyfile in the repo.
- `monitoring/` (Prometheus config, alert rules), the monitoring override, Grafana provisioning and any dashboard JSON.
- Alertmanager, so nothing sends an alert out.
- `.trivyignore`; a Trivy scan of the mock image, the files and the Compose file in CI.
- Image tags and a registry, so rollback is a rebuild.
- A scheduled Postgres dump and a tested restore.
- Log rotation and a log collector.
- A CI run of any of it: the repo is not pushed.
