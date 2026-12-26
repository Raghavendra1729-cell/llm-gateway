# Observability

How I watch the gateway, the VM, the backing services, and the public sites. The day-to-day commands, backups, and incident steps are in [OPERATIONS.md](OPERATIONS.md).

## What I measure and why

I collect metrics from every layer in `docker-compose.monitoring.yml` and (on the VM) `docker-compose.monitoring.prod.yml`.

| Layer | Source | What it measures |
|---|---|---|
| App | Gateway `/metrics` (`app/services/metrics.py`) | RED (rate, errors, duration) per alias and provider, plus tokens, limiter refusals, failovers, provider and breaker state, Redis errors, and usage-writer slots and unwritten rows. On the VM, Prometheus also scrapes Diablo's `/metrics` |
| Host | `node_exporter` (VM only) | USE (utilisation, saturation, errors) for CPU, memory, load, pressure, swap, and root disk |
| Containers | `cAdvisor` (VM only) | CPU, memory against limit, network traffic, restarts, and out-of-memory kills for every container on the VM, including Diablo's |
| Postgres | `postgres_exporter` | Database up, connections used against `max_connections`, database size, and transactions per second |
| Redis | `redis_exporter` | Redis up, memory used, connected clients, and commands per second |
| Proxy | Caddy (`caddy:9180`, internal listener, no host port) | Requests per second by status code and p95 request duration per site |
| Outside URLs | `blackbox_exporter` (`http_2xx`) | Fetches the two public `/ready` URLs over HTTPS and reads TLS certificate expiry (`probe_ssl_earliest_cert_expiry`) |
| Backups | `scripts/backup.sh` + `node_exporter` textfile collector | Writes `/srv/backups/metrics/backup_gateway.prom` with the last good dump time and size |
| Logs | Alloy reads every container's log from Docker, Loki keeps it for 3 days | Lines of both apps, and warnings and errors of the rest, searchable by level, service and request id |
| Monitoring | Prometheus (`localhost:9090`), Alertmanager (`alertmanager:9093`), Loki (`loki:3100`) and Alloy (`alloy:12345`) | Prometheus scrapes itself and the others so monitoring watches its own health |

The four golden signals are covered across these panels: latency by gateway added latency, time to first token, Caddy p95 duration, and probe duration; traffic by `gateway_requests_total`, `gateway_tokens_total`, and Caddy requests per second; errors by non-ok request statuses, `gateway_refused_total`, `gateway_redis_errors_total`, and `probe_success`; and saturation by `gateway_usage_slots_held`, `gateway_usage_rows_unwritten`, host CPU/memory/disk, container memory against limit, and Postgres connections.

## How it is wired

```text
gateway /metrics  --+
diablo /metrics   --+
node_exporter     --+
cAdvisor          --+--> Prometheus --(rules)--> Alertmanager
postgres_exporter --+        |
redis_exporter    --+        +--> Grafana
caddy :9180       --+
blackbox_exporter --+

container logs (docker) --> Alloy --> Loki --> Grafana --> Caddy /grafana (one dashboard)
```

One Grafana dashboard is public, through Caddy (see [The public overview](#the-public-overview)). Nothing else in the monitoring stack is published to the internet. The exporters publish no host ports and only talk to Prometheus over the Compose networks. Prometheus (9090), Grafana (3001), and Alertmanager (9093) bind to `127.0.0.1` only, and Caddy answers 404 to `/metrics` on both public sites and on its internal `caddy:8081` listener.

The app containers have memory limits in `docker-compose.prod.yml` (see [OPERATIONS.md](OPERATIONS.md#memory-limits)). Every monitoring container has one too (Prometheus 1 GB, Grafana 1 GB, cAdvisor 256 MB, Loki 256 MB, Alloy 256 MB, Alertmanager and the other exporters 128 MB each). The exporters run with a read-only filesystem, all Linux capabilities dropped (`cap_drop: [ALL]`), and `no-new-privileges` (except cAdvisor, which keeps `SYSLOG` to read `/dev/kmsg` for out-of-memory kills). Prometheus scrapes every 15 seconds and keeps 15 days or 4 GB of data, whichever comes first, so monitoring cannot fill the disk or starve the apps on a small VM.

`monitoring/targets/` holds the laptop scrape targets: the local gateway probe, Diablo and Sasta on `host.docker.internal`, and empty files for the Linux host exporters and Caddy. On the VM, `docker-compose.monitoring.prod.yml` mounts `monitoring/targets.prod/` in its place to scrape `node-exporter`, `cadvisor`, `caddy:9180` and the gateway's public HTTPS `/ready` URL, with `sasta.yml` empty.

Diablo is optional. `docker-compose.monitoring.diablo.yml` adds its scrape target (`diablo:8200` over the `monitor` network), its public URL (`monitoring/targets.diablo/`), its alert rules and its dashboard. `scripts/deploy.sh` uses that file only when `/srv/diablo/monitoring/alerts.yml` exists, so a VM with only the gateway has no dead targets, no firing alerts and no empty panels for it.

Bearer tokens for scraping the gateway and Diablo live in `monitoring/metrics_token` and `monitoring/diablo_token` (ignored by git, owned by uid 65534 on Linux, mode 600). `scripts/deploy.sh` writes `metrics_token` and `monitoring/alertmanager/webhook_url` from `.env`, creates `/srv/backups/metrics` for the backup textfile, and restarts Prometheus, Grafana, Loki and Alloy so they pick up updated files.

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
| `BackupStale` | The last good gateway database dump is more than 26 hours old | `30m` | `warning` |

`SiteDown` waits 2 minutes so a short deploy restart or one dropped probe does not fire a critical alert. `ContainerRestarting` counts start-time changes on the same container series, so a normal deploy (which creates a new container) does not trigger it while a crash loop does. `BackupStale` uses 26 hours because cron runs once a night, leaving a 2-hour margin before flagging a missed dump.

Alertmanager (`monitoring/alertmanager/alertmanager.yml`) groups alerts by `alertname` and `job` (`group_wait: 30s`, `group_interval: 5m`, `repeat_interval: 4h`, or `1h` for `critical`). Its inhibit rules mute symptoms when the cause is firing:

- A `critical` alert mutes a `warning` with the same `alertname` and `instance`.
- `PostgresDown` mutes `PostgresConnectionsHigh` and `UsageBacklog`.
- `RedisDown` mutes `RedisMemoryHigh` and `RedisErrors`.
- `GatewayDown` mutes `ProviderDown`, `BreakerOpen`, `ErrorRate`, and `RefusalRate`.

The root receiver in `monitoring/alertmanager/alertmanager.yml` is `none`, so alerts show on the Alertmanager and Prometheus pages only. To get notifications, I set `ALERT_WEBHOOK_URL` in `.env` (`scripts/deploy.sh` writes it to `monitoring/alertmanager/webhook_url`) and change the root receiver to `webhook` in `monitoring/alertmanager/alertmanager.yml`. No alert is sent anywhere outside the VM today.

## Logs

Both apps write one JSON object per line, with `level`, `msg` and `request_id`. `docker logs` still works, but it shows one container at a time and forgets a container when a deploy replaces it. So Alloy (`monitoring/alloy/config.alloy`) reads the logs of every container of the two Compose projects and sends them to Loki (`monitoring/loki/loki.yml`).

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
- **Load.** The visitor cannot choose the query or the time range. Prometheus runs at most 4 queries at once and stops one after 20 s or 5 million samples. Prometheus and Grafana may each use half a CPU of the two the VM has and have a memory limit, so a flood makes this page slow or restarts one of the two, while the gateway keeps its own CPU and memory. There is no cache and no limit per visitor.
- **Repeatable.** The dashboard is `monitoring/grafana/public/overview.json`. After each deploy `scripts/public_dashboard.py` puts it into Grafana and shares it under a fixed address. It reads `GRAFANA_ADMIN_PASSWORD` from the environment and never prints it. Panels with an id from 100 up are Diablo's, and it leaves them out when Diablo is not installed.
- **What the page still shows.** Grafana writes the address of its data source into the page (`http://prometheus:9090`) and has no switch for that. It is the service name from this repository and does not answer from outside.
- **Going back.** Grafana 13 has its own volume (`grafana13`), and the one of version 11 (`grafanadata`) stays as it was. So a rollback to an older commit starts 11.3.1 on the database it knows. I also tried one volume in 11.3.1, then 13.4.1, then 11.3.1 again: each version started and found the dashboard I had saved. Nothing in either volume is worth keeping: the dashboards and the sharing come from this repository.
- **To take it offline.** Remove the `/grafana` part of the `Caddyfile` and deploy, or pause sharing in Grafana (the next deploy turns it on again).

## Dashboards

Four dashboards live as JSON files in `monitoring/grafana/dashboards/` (plus Diablo's dashboard mounted on the VM). Grafana loads them with `allowUiUpdates: false`, so they cannot be edited in the UI; changes go through git.

- **LLM gateway** (`llm-gateway.json`): how the gateway is serving traffic: request and error rates by status, alias, and provider, added latency and time to first token, tokens, refusals, failovers, provider and breaker state, usage queue, Redis errors, running version, and optional panels for Sasta Ollama and Diablo.
- **Logs** (`logs.json`): lines by level and by service, recent warnings and errors, and a search for one request id across the gateway and Diablo.
- **Host and containers** (`host-containers.json`): whether the VM, a container, a store or Caddy is under pressure: host CPU, memory, disk, load, pressure, and swap; per-container CPU, memory as a share of limit, network, restarts, and OOM kills; Postgres and Redis health and load; and Caddy request rate and p95 duration.
- **Availability and latency (SLO)** (`slo.json`): whether the public sites and gateway meet their availability and latency targets over 7 days and how much time is left on each TLS certificate.

The SLO panels compute 7-day availability from `probe_success`, the remaining error budget for a 99.5% target over 7 days, and the days left before each certificate expires from `probe_ssl_earliest_cert_expiry`, alongside the 7-day gateway success ratio and share of requests with added latency under 100 ms.

## How to open it

Open one SSH tunnel from a laptop to reach all three UIs on localhost:

```bash
ssh -L 3001:localhost:3001 -L 9090:localhost:9090 -L 9093:localhost:9093 ubuntu@<vm-ip>
```

- Grafana: `http://localhost:3001/grafana/` (user `admin`, password `GRAFANA_ADMIN_PASSWORD` from `.env`)
- Prometheus: `http://localhost:9090` (`/targets` for scrape health, `/alerts` for pending and firing alerts, `/rules` for loaded rule groups)
- Alertmanager: `http://localhost:9093`

## Checks in CI

The `checks` job in `.github/workflows/ci.yml` validates the monitoring config on every push and pull request:

- `docker compose config -q` across all four Compose files with dummy env values.
- `promtool check config` on `monitoring/prometheus.yml` twice, once with `monitoring/targets` (laptop) and once with `monitoring/targets.prod` (VM). This also checks the rule files.
- `promtool test rules` on the unit tests in `monitoring/rules/tests/infrastructure_test.yml`.
- `amtool check-config` on `monitoring/alertmanager/alertmanager.yml`.
- `caddy validate` on `Caddyfile`.
- Loki's `-verify-config`, and `alloy fmt --test` and `alloy validate` on the two log configs.
- Every dashboard file is valid JSON with unique panel ids.

`tests/monitoring/run.sh` is not part of CI because it downloads several large images. It starts the real Caddy, Grafana, Prometheus, Loki and Alloy as a throwaway project and checks that the public page and every panel answer through Caddy, that the other Grafana paths it tries are 404 there, also with the admin login, and that a log line arrives in Loki with only the three labels. I run it after changing any of these.

A rule unit test feeds made-up time series (such as a root disk sitting at 10% free, a crashing container, or a failing probe) into the real alert rules at fixed time steps. `promtool` evaluates the rules and checks that the expected alerts fire with the right labels and annotations after their `for` window and stay quiet before it.

## What is not monitored

- The blackbox probe runs on the same VM, so if the whole VM is down nothing on it can alert. The GitHub Actions uptime workflow (`.github/workflows/uptime.yml`) is the only check from outside the VM.
- No notification channel is switched on.
- Diablo's Postgres and Qdrant have no exporter because they are on Diablo's own network; cAdvisor still shows their CPU, memory, and restarts.
- `node_exporter` runs without host networking, so host network counters are not collected; per-container network traffic comes from cAdvisor.
- No tracing; one request id (`X-Request-Id`) links the gateway and Diablo logs.
- `postgres_exporter` logs in with the gateway's own database user instead of a read-only monitoring role.
- The backup metric covers the gateway's dump only.

## What I checked on the VM

On 2026-12-22, after the deploy that added this stack (through the normal pipeline, 36 s on the VM):

- Every Prometheus target was up: gateway, diablo, node, cadvisor, postgres, redis, caddy, both probes, prometheus and alertmanager.
- Every rule group loaded with health `ok`, Diablo's included, and no alert was pending or firing.
- Prometheus listed Alertmanager as active, and Grafana had the three dashboards plus Diablo's.
- Both probes returned 1 and reported about 84 days left on each certificate.
- cAdvisor named every container of both apps, and its log said it was watching for out-of-memory kills.
- I ran `scripts/backup.sh` by hand, and 20 seconds later Prometheus had `backup_last_success_timestamp_seconds`.
- Memory in use: Prometheus 39 MB, Grafana 62 MB, cAdvisor 35 MB, each of the others under 15 MB.
- From my laptop, ports 9090, 9093, 3001, 9180, 9100 and 8080 on the VM did not answer, and `/metrics` was 404 on both sites.
- `deploy.sh` saw that the `Caddyfile` had changed and recreated Caddy by itself.

I have not seen any of the new alerts fire on the VM. The rule unit tests are the only proof that they do.
