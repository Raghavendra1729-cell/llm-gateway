# Observability

How I watch the gateway, the server, the databases and the public sites. What to do when something is wrong is in [OPERATIONS.md](OPERATIONS.md).

## What is measured

| Layer | Source | What it measures |
|---|---|---|
| Apps | `/metrics` of the gateway ([below](#gateway-metrics)) and of Diablo | Rate, errors and duration per alias and provider, tokens, refusals, failovers, breakers, the usage queue |
| Server | `node_exporter` | CPU, memory, load, pressure, swap, root disk, and the backup metric that `scripts/backup.sh` writes |
| Containers | cAdvisor | CPU, memory against the limit, network, restarts and out-of-memory kills of every container, Diablo's included |
| Databases | `postgres_exporter`, `redis_exporter` | Up, connections, size, memory, commands per second |
| Proxy | Caddy (`caddy:9180`, no host port) | Requests by status code and p95 duration per site |
| Public sites | `blackbox_exporter` | Fetches both public `/ready` URLs over HTTPS and reads when the certificates expire |
| Outside | `.github/workflows/uptime.yml` | Every 30 minutes GitHub asks `/health` and `/ready` of both sites and checks that the certificates are good for 14 more days. A failed run emails me |
| Logs | Alloy and Loki | The lines of both apps, and warnings and errors of the rest, for 3 days |

## How it is wired

```mermaid
flowchart TB
    A["/metrics of Diablo<br/>and the gateway"] --> P["Prometheus<br/>15 days or 4 GB"]
    E["Caddy, and the<br/>exporters for host,<br/>containers, stores<br/>and public URLs"] --> P
    L["Container logs"] --> AL["Alloy"] --> LO["Loki<br/>3 days"] --> G
    P -->|"rules"| AM["Alertmanager"]
    P --> G["Grafana"]
    G -->|"one dashboard,<br/>through Caddy"| V["Everybody"]
    G -->|"all dashboards,<br/>ssh tunnel"| T["My laptop"]
```

The arrows follow the data. Numbers and logs take separate ways and meet in Grafana.

One dashboard is public ([below](#the-public-overview)). Prometheus, Grafana and Alertmanager listen on `127.0.0.1` only, the exporters, Loki and Alloy publish no port at all, and Caddy answers 404 to `/metrics` on both public sites and on its internal listener.

Every container has a memory limit ([OPERATIONS.md](OPERATIONS.md#memory-limits)). The exporters, Loki and Alloy run with a read-only filesystem and no Linux capabilities; cAdvisor is the exception: it runs as root with Docker's default capabilities, and with `SYSLOG` to see out-of-memory kills. Prometheus scrapes every 15 seconds.

`monitoring/targets/` holds the laptop scrape targets: the local gateway probe, Diablo and Sasta on `host.docker.internal`. On the server, `docker-compose.monitoring.prod.yml` mounts `monitoring/targets.prod/` in its place.

Diablo is optional. `docker-compose.monitoring.diablo.yml` adds its scrape target (`diablo:8200` over the `monitor` network), its public URL (`monitoring/targets.diablo/`), its alert rules and its dashboard. `scripts/deploy.sh` uses that file only when `/srv/diablo/monitoring/alerts.yml` exists, so a VM with only the gateway has no dead targets, no firing alerts and no empty panels for it.

Bearer tokens for scraping the gateway and Diablo live in `monitoring/metrics_token` and `monitoring/diablo_token` (ignored by git, owned by uid 65534 on Linux, mode 600). `scripts/deploy.sh` writes `metrics_token` and `monitoring/alertmanager/webhook_url` from `.env`, creates `/srv/backups/metrics` for the backup textfile, and restarts Prometheus, Grafana, Loki, Alloy, Alertmanager and the blackbox exporter so they pick up updated files.

## Gateway metrics

`GET /metrics` is Prometheus text, from `app/services/metrics.py`. No label is a key, a user or a prompt.

| Name | Type | Labels | What it tells you |
|---|---|---|---|
| `gateway_requests_total` | counter | `alias`, `provider`, `status` | every chat request that ended. `provider` is `none` when no provider was tried |
| `gateway_added_latency_seconds` | histogram | none | time the gateway itself added to a request, from after the key check, in whole milliseconds. For a stream this includes waiting for a client that reads slowly |
| `gateway_ttft_seconds` | histogram | `provider` | time to the first chunk with output; for non-streaming, until the whole answer arrived |
| `gateway_tokens_total` | counter | `direction` (`prompt`, `completion`) | tokens served |
| `gateway_rate_limited_total` | counter | `kind` | 429s by `error.code`: `rate_limit_exceeded`, `user_rate_limit_exceeded`, `budget_exceeded`. It does not count the 503 refusals |
| `gateway_refused_total` | counter | `reason` | every request refused at admission, by `error.code` |
| `gateway_failovers_total` | counter | `from_provider`, `to_provider` | requests moved to the next provider |
| `gateway_provider_up` | gauge | `provider` | 1 when the provider is not down or disabled. The breaker has its own gauge |
| `gateway_breaker_open` | gauge | `provider` | 1 when its breaker is open |
| `gateway_usage_slots_held` | gauge | none | requests in flight holding a place for their usage row; 0 when idle |
| `gateway_usage_rows_unwritten` | gauge | none | usage rows queued or being written, not yet in Postgres |
| `gateway_usage_rows_dropped_total` | counter | none | usage rows given up on. A database that is down is retried and never counted here |
| `gateway_redis_errors_total` | counter | none | Redis calls that failed |
| `gateway_build_info` | gauge | `version` | always 1; the label is the running version, from `GIT_SHA` |

- **`status`** is the status of the usage row: `ok`, `upstream_error`, `upstream_timeout`, `upstream_rejected`, `no_provider_available`, `stream_error` or `client_cancelled`.
- **`reason`** is one of the three 429 codes above, one of the 503s `limiter_unavailable`, `usage_backlog_full` and `budget_unavailable`, or `invalid_request` when the request is bigger than the key's limits.
- **A dropped usage row** means that Postgres rejected the row, or that the error was not a database error.
- **`version`** is the commit's first 7 characters, or `dev` for a local build. It is set when `/metrics` is read.

When `METRICS_TOKEN` is set, `/metrics` needs `Authorization: Bearer <token>`; a missing or wrong one gets 401. When it is empty, `/metrics` answers anyone and the gateway logs a warning at startup. On the public host name Caddy answers 404 whatever the token.

Diablo's app shares the `monitor` network with Prometheus, so code running inside Diablo can read Prometheus's API, which has no login. I accept that: the API is read-only there, holds only these numbers, and shows the path of the token files but not their content. The alternative, a proxy in front of Prometheus, is more to run and to get wrong.

## Alerts

Rules live in `monitoring/rules/gateway.yml` (app) and `monitoring/rules/infrastructure.yml` (host, containers, stores, probes, backups). On the VM, Prometheus also loads Diablo's alert rules from `/srv/diablo/monitoring/alerts.yml`.

| Alert | What it means | `for` | Severity |
|---|---|---|---|
| `GatewayDown` | Prometheus cannot scrape the gateway (`up{job="gateway"} == 0`) | `1m` | `critical` |
| `ProviderDown` | A non-sim provider cannot take traffic (`gateway_provider_up == 0`) | `2m` | `warning` |
| `BreakerOpen` | The circuit breaker is open for a non-sim provider | `1m` | `warning` |
| `ErrorRate` | Over 5% of finished non-demo requests ended in an error status (excluding `client_cancelled`) | `5m` | `critical` |
| `RefusalRate` | More than 1 refused request per second over 5 minutes (`gateway_refused_total`) | `10m` | `warning` |
| `RedisErrors` | Any Redis calls failed over 5 minutes (`gateway_redis_errors_total`) | `2m` | `warning` |
| `UsageRowsDropped` | A usage row could not be written and was dropped in the last 15 minutes | none | `warning` |
| `UsageBacklog` | Unwritten usage rows are above 800 (80% of the default `USAGE_BUFFER_MAX` of 1000) | `2m` | `warning` |
| `TargetDown` | Prometheus cannot scrape an exporter, Caddy, probe, Alertmanager, Loki or Alloy | `3m` | `warning` |
| `LogLinesDropped` | Alloy gave up on sending some lines to Loki in the last 15 minutes | `5m` | `warning` |
| `HostDiskFilling` | Less than 15% of the root disk is free | `10m` | `warning` |
| `HostDiskAlmostFull` | Less than 5% of the root disk is free | `5m` | `critical` |
| `HostMemoryLow` | Less than 10% of host memory is available | `10m` | `warning` |
| `HostHighLoad` | The 5-minute load average is more than twice the CPU count | `15m` | `warning` |
| `ContainerRestarting` | The same container restarted at least twice in 15 minutes | `2m` | `critical` |
| `ContainerOutOfMemory` | A container was killed for exceeding its memory limit in the last 10 minutes | none | `critical` |
| `ContainerMemoryNearLimit` | A container's working set is above 90% of its memory limit | `10m` | `warning` |
| `PostgresDown` | `postgres_exporter` cannot log in to the gateway's Postgres | `1m` | `critical` |
| `PostgresConnectionsHigh` | More than 80% of Postgres `max_connections` are in use | `5m` | `warning` |
| `RedisDown` | `redis_exporter` cannot reach Redis | `1m` | `critical` |
| `RedisMemoryHigh` | Redis uses more than 128 MB; it starts to drop keys at 192 MB | `10m` | `warning` |
| `SiteDown` | A public `/ready` probe does not answer HTTP 200 | `2m` | `critical` |
| `SiteSlow` | Average `/ready` probe duration over 5 minutes is above 2 s | `10m` | `warning` |
| `CertificateExpiring` | A TLS certificate expires in less than 14 days | `1h` | `warning` |
| `BackupStale` | The last good database dump of the gateway or of Diablo is more than 26 hours old | `30m` | `warning` |

`SiteDown` waits 2 minutes so a short deploy restart or one dropped probe does not fire a critical alert. `ContainerRestarting` counts start-time changes on the same container series, so a normal deploy (which creates a new container) does not trigger it while a crash loop does. `BackupStale` uses 26 hours because cron runs once a night, leaving a 2-hour margin before flagging a missed dump.

Alertmanager (`monitoring/alertmanager/alertmanager.yml`) groups alerts by `alertname` and `job` (`group_wait: 30s`, `group_interval: 5m`, `repeat_interval: 4h`, or `1h` for `critical`). Its inhibit rules mute symptoms when the cause is firing:

- `HostDiskAlmostFull` mutes `HostDiskFilling` on the same machine.
- `PostgresDown` mutes `PostgresConnectionsHigh` and `UsageBacklog`.
- `RedisDown` mutes `RedisMemoryHigh` and `RedisErrors`.
- `GatewayDown` mutes `ProviderDown`, `BreakerOpen`, `ErrorRate`, and `RefusalRate`.

Alerts show on the Alertmanager and Prometheus pages. To send them to a webhook as well, set `ALERT_WEBHOOK_URL` in `.env` and change the root receiver from `none` to `webhook` in `monitoring/alertmanager/alertmanager.yml`.

## Logs

Both apps write one JSON object per line, with `level`, `msg` and `request_id`. Only the lines of the web server when it starts or stops are plain text. `docker logs` still works, but it shows one container at a time and forgets a container when a deploy replaces it. So Alloy (`monitoring/alloy/config.alloy`) reads the logs of every container of the two Compose projects and sends them to Loki (`monitoring/loki/loki.yml`).

- **Labels are only `project`, `service` and `level`.** Loki stores every combination of labels as its own stream. A request id or a user as a label would make thousands of small streams, which is the usual way to break Loki. They stay inside the line and are searched there.
- **Level.** The apps, Caddy, Postgres and the monitoring containers write it in different ways. Alloy turns them into `debug`, `info`, `warning` or `error`. A line without a level counts as `info`.
- **One request across both apps.** Diablo sends its request id to the gateway in `X-Request-Id`, and both log it. On the **Logs** dashboard I paste the id and see the lines of both in order.
- **Only what helps to find a problem.** All lines of the two apps, but only warnings and errors of the databases, Caddy and the monitoring itself.
- **Limits.** 3 days, then Loki deletes. Loki has no limit in bytes, so I also cap what it accepts at 1 MB per second, and `HostDiskFilling` watches the disk.
- **The Docker socket.** Alloy needs `/var/run/docker.sock` to find containers and read their logs. The mount is read-only, but that only protects the file: whoever controls Alloy can still ask Docker to start a container, which is as good as root on the VM. I accept it because Alloy publishes no port, has no capabilities, a read-only disk and a pinned version, and because cAdvisor already has the same access. The alternative is a socket proxy that lets only read calls through.

## The public overview

https://gateway-raghav.duckdns.org/grafana opens one Grafana dashboard for everybody: whether the sites are up, 7 day availability, requests, failovers, errors, the time the gateway adds, CPU, memory and disk of the VM, container memory against its limit, backup age and, when Diablo is installed, its answer times and tools.

- **Why not anonymous login.** Anonymous visitors in Grafana can send any query to any data source, logs included. A shared dashboard only runs the queries stored in it: the visitor sends a panel number, not a query.
- **What Caddy lets through.** The page, its scripts and styles (`/grafana/public/`), the description of that one dashboard and `POST .../panels/<number>/query`. Everything else under `/grafana` is 404: login, the rest of the API, explore, every other dashboard. Caddy also removes `Authorization` and `Cookie`, so a stolen admin password is useless from outside. Real login only works through the SSH tunnel.
- **What is not on it.** No logs, addresses, key names, users, prompts or versions. Request numbers include my tests and the example traffic, and the page says so.
- **Load.** The visitor cannot choose the query or the time range. Prometheus runs at most 4 queries at once and stops one after 20 s or 5 million samples. Prometheus and Grafana may each use half a CPU of the two the VM has and have a memory limit, so a flood makes this page slow or restarts one of the two, while the gateway keeps its own CPU and memory.
- **Repeatable.** The dashboard is `monitoring/grafana/public/overview.json`. After each deploy `scripts/public_dashboard.py` puts it into Grafana and shares it under a fixed address. It reads `GRAFANA_ADMIN_PASSWORD` from the environment and never prints it. Panels with an id from 100 up are Diablo's, and it leaves them out when Diablo is not installed.
- **What the page still shows.** Grafana writes the address of its data source into the page (`http://prometheus:9090`) and has no switch for that. It is the service name from this repository and does not answer from outside.
- **Going back.** Grafana 13 has its own volume (`grafana13`), and the one of version 11 (`grafanadata`) stays as it was. So a rollback to an older commit starts 11.3.1 on the database it knows. Nothing in either volume is worth keeping: the dashboards and the sharing come from this repository.
- **To take it offline.** Remove the `/grafana` part of the `Caddyfile` and deploy, or pause sharing in Grafana (the next deploy turns it on again).

## Dashboards

Four dashboards live as JSON files in `monitoring/grafana/dashboards/`, plus Diablo's, which is mounted from its own repo on the server and changes with Diablo's deploys. Grafana loads them with `allowUiUpdates: false`, so they cannot be edited in the UI; changes go through git.

- **LLM gateway** (`llm-gateway.json`): how the gateway is serving traffic: request and error rates by status, alias, and provider, added latency and time to first token, tokens, refusals, failovers, provider and breaker state, usage queue, Redis errors, running version, and optional panels for Sasta Ollama and Diablo.
- **Logs** (`logs.json`): lines by level and by service, recent warnings and errors, and a search for one request id across the gateway and Diablo.
- **Host and containers** (`host-containers.json`): whether the VM, a container, a store or Caddy is under pressure: host CPU, memory, disk, load, pressure, and swap; per-container CPU, memory as a share of limit, network, restarts, and OOM kills; Postgres and Redis health and load; and Caddy request rate and p95 duration.
- **Availability and latency (SLO)** (`slo.json`): whether the public sites and gateway meet their availability and latency targets over 7 days and how much time is left on each TLS certificate.

The SLO panels compute 7-day availability from `probe_success`, the remaining error budget for a 99.5% target over 7 days, and the days left before each certificate expires from `probe_ssl_earliest_cert_expiry`, alongside the 7-day gateway success ratio and share of requests with added latency under 100 ms.

## How to open it

Open one SSH tunnel from a laptop to reach all three UIs on localhost:

```bash
ssh -L 3001:localhost:3001 -L 9090:localhost:9090 -L 9093:localhost:9093 <user>@<host>
```

- Grafana: `http://localhost:3001/grafana/` (user `admin`, password `GRAFANA_ADMIN_PASSWORD` from `.env`; it reads that variable only on its first start, later use `docker compose exec grafana grafana cli admin reset-admin-password ...`)
- Prometheus: `http://localhost:9090` (`/targets` for scrape health, `/alerts` for pending and firing alerts, `/rules` for loaded rule groups)
- Alertmanager: `http://localhost:9093`

## How it is checked

CI validates every config on each push: `promtool` with both sets of targets, `amtool`, `caddy validate`, Loki, Alloy and the dashboard files ([DEPLOYMENT.md](DEPLOYMENT.md#from-push-to-live)).

`tests/monitoring/run.sh` is for my laptop, because it downloads several large images. It starts the real Caddy, Grafana, Prometheus, Loki and Alloy as a throwaway project and checks that the public page and every panel answer through Caddy, that the other Grafana paths it tries are 404 there, also with the admin login, and that a log line arrives in Loki with only the three labels. I run it after changing any of these.

The rule unit tests (`monitoring/rules/tests/`) feed made-up time series, such as a disk at 10% free or a crashing container, into the real alert rules, and check that the alert fires after its `for` window and stays quiet before it.

On the server, after the deploy that added this stack (2026-12-22), I checked that every Prometheus target was up and every rule group loaded, that both probes answered, that cAdvisor named every container of both apps, that a backup run showed up as a metric 20 seconds later, and that from my laptop the ports 9090, 9093, 3001, 9180, 9100 and 8080 did not answer.
