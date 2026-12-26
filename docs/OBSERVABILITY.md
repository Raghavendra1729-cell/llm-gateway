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
| Monitoring | Prometheus (`localhost:9090`) and Alertmanager (`alertmanager:9093`) | Prometheus scrapes itself and Alertmanager so monitoring watches its own health |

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
```

Nothing in the monitoring stack is published to the internet. The exporters publish no host ports and only talk to Prometheus over the Compose networks. Prometheus (9090), Grafana (3001), and Alertmanager (9093) bind to `127.0.0.1` only, and Caddy answers 404 to `/metrics` on both public sites and on its internal `caddy:8081` listener.

The app containers have memory limits in `docker-compose.prod.yml` (see [OPERATIONS.md](OPERATIONS.md#memory-limits)). Every monitoring container has one too (Prometheus 1 GB, Grafana 512 MB, cAdvisor 256 MB, Alertmanager and the other exporters 128 MB each). The exporters run with a read-only filesystem, all Linux capabilities dropped (`cap_drop: [ALL]`), and `no-new-privileges` (except cAdvisor, which keeps `SYSLOG` to read `/dev/kmsg` for out-of-memory kills). Prometheus scrapes every 15 seconds and keeps 15 days or 4 GB of data, whichever comes first, so monitoring cannot fill the disk or starve the apps on a small VM.

`monitoring/targets/` holds the laptop scrape targets: the local gateway probe, Diablo and Sasta on `host.docker.internal`, and empty files for the Linux host exporters and Caddy. On the VM, `docker-compose.monitoring.prod.yml` mounts `monitoring/targets.prod/` in its place to scrape `node-exporter`, `cadvisor`, `caddy:9180`, `diablo:8200` over the `monitor` network, and the two public HTTPS `/ready` URLs, with `sasta.yml` empty.

Bearer tokens for scraping the gateway and Diablo live in `monitoring/metrics_token` and `monitoring/diablo_token` (ignored by git, owned by uid 65534 on Linux, mode 600). `scripts/deploy.sh` writes `metrics_token` and `monitoring/alertmanager/webhook_url` from `.env`, creates `/srv/backups/metrics` for the backup textfile, and restarts Prometheus so it picks up updated files.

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
| `TargetDown` | Prometheus cannot scrape an exporter, Caddy, probe, or Alertmanager | `3m` | `warning` |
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

## Dashboards

Three dashboards live as JSON files in `monitoring/grafana/dashboards/` (plus Diablo's dashboard mounted on the VM). Grafana loads them with `allowUiUpdates: false`, so they cannot be edited in the UI; changes go through git.

- **LLM gateway** (`llm-gateway.json`): how the gateway is serving traffic: request and error rates by status, alias, and provider, added latency and time to first token, tokens, refusals, failovers, provider and breaker state, usage queue, Redis errors, running version, and optional panels for Sasta Ollama and Diablo.
- **Host and containers** (`host-containers.json`): whether the VM, a container, a store or Caddy is under pressure: host CPU, memory, disk, load, pressure, and swap; per-container CPU, memory as a share of limit, network, restarts, and OOM kills; Postgres and Redis health and load; and Caddy request rate and p95 duration.
- **Availability and latency (SLO)** (`slo.json`): whether the public sites and gateway meet their availability and latency targets over 7 days and how much time is left on each TLS certificate.

The SLO panels compute 7-day availability from `probe_success`, the remaining error budget for a 99.5% target over 7 days, and the days left before each certificate expires from `probe_ssl_earliest_cert_expiry`, alongside the 7-day gateway success ratio and share of requests with added latency under 100 ms.

## How to open it

Open one SSH tunnel from a laptop to reach all three UIs on localhost:

```bash
ssh -L 3001:localhost:3001 -L 9090:localhost:9090 -L 9093:localhost:9093 ubuntu@<vm-ip>
```

- Grafana: `http://localhost:3001` (user `admin`, password `GRAFANA_ADMIN_PASSWORD` from `.env`)
- Prometheus: `http://localhost:9090` (`/targets` for scrape health, `/alerts` for pending and firing alerts, `/rules` for loaded rule groups)
- Alertmanager: `http://localhost:9093`

## Checks in CI

The `checks` job in `.github/workflows/ci.yml` validates the monitoring config on every push and pull request:

- `docker compose config -q` across all four Compose files with dummy env values.
- `promtool check config` on `monitoring/prometheus.yml` twice, once with `monitoring/targets` (laptop) and once with `monitoring/targets.prod` (VM). This also checks the rule files.
- `promtool test rules` on the unit tests in `monitoring/rules/tests/infrastructure_test.yml`.
- `amtool check-config` on `monitoring/alertmanager/alertmanager.yml`.
- `caddy validate` on `Caddyfile`.

A rule unit test feeds made-up time series (such as a root disk sitting at 10% free, a crashing container, or a failing probe) into the real alert rules at fixed time steps. `promtool` evaluates the rules and checks that the expected alerts fire with the right labels and annotations after their `for` window and stay quiet before it.

## What is not monitored

- The blackbox probe runs on the same VM, so if the whole VM is down nothing on it can alert. The GitHub Actions uptime workflow (`.github/workflows/uptime.yml`) is the only check from outside the VM.
- No notification channel is switched on.
- Diablo's Postgres and Qdrant have no exporter because they are on Diablo's own network; cAdvisor still shows their CPU, memory, and restarts.
- `node_exporter` runs without host networking, so host network counters are not collected; per-container network traffic comes from cAdvisor.
- No log aggregation: logs are JSON lines in `docker logs` with a 50 MB cap per container.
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
