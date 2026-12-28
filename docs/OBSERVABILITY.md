# Observability

How I watch the gateway, the server, the databases and the public sites. What to do when something is wrong is in [OPERATIONS.md](OPERATIONS.md).

## What is measured

| Layer | Source | What it measures |
|---|---|---|
| Apps | `/metrics` of the gateway ([below](#gateway-metrics)) and of Diablo | Requests, errors, times, tokens, refusals, failovers, breakers, the usage queue |
| Server | `node_exporter` | CPU, memory, load, swap, disk, and the time of the last backup |
| Containers | cAdvisor | CPU, memory against the limit, network, restarts and out-of-memory kills of every container, Diablo's included |
| Databases | `postgres_exporter`, `redis_exporter` | Up, connections, size, memory, commands per second |
| Proxy | Caddy | Requests by status code and duration per site |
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

The arrows follow the data. Numbers and logs take separate ways and meet in Grafana. Prometheus scrapes every 15 seconds.

- **Nothing here is public except [one dashboard](#the-public-overview).** Prometheus, Grafana and Alertmanager listen on `127.0.0.1` only, and the exporters, Loki and Alloy publish no port at all.
- **Limits.** Every container has a [memory limit](OPERATIONS.md#memory-limits). The exporters, Loki and Alloy have a read-only disk and no Linux capabilities. cAdvisor is the exception: it runs as root, because it reads Docker and the kernel log.
- **Tokens.** Prometheus reads the bearer tokens of both apps from `monitoring/metrics_token` and `monitoring/diablo_token`. Each app's deploy writes its own file, and neither is in git.
- **Diablo is optional.** `docker-compose.monitoring.diablo.yml` adds its scrape target, public URL, alert rules and dashboard. `deploy.sh` uses that file only when Diablo is installed.
- **Diablo can read Prometheus,** because it shares a network with it and Prometheus has no login. I accept that: there are only numbers in it.

## Gateway metrics

`GET /metrics` is Prometheus text, from `app/services/metrics.py`. No label is a key, a user or a prompt.

| Name | Type | Labels | What it tells you |
|---|---|---|---|
| `gateway_requests_total` | counter | `alias`, `provider`, `status` | every chat request that ended, with the [status](API.md#admin-header-x-admin-key) of its usage row. `provider` is `none` when no provider was tried |
| `gateway_added_latency_seconds` | histogram | none | time the gateway itself added, from after the key check, in whole milliseconds. For a stream this includes waiting for a client that reads slowly |
| `gateway_ttft_seconds` | histogram | `provider` | time to the first chunk with output; for non-streaming, until the whole answer arrived |
| `gateway_tokens_total` | counter | `direction` (`prompt`, `completion`) | tokens served |
| `gateway_refused_total` | counter | `reason` | requests refused before a provider was called, by `error.code` |
| `gateway_rate_limited_total` | counter | `kind` | only the 429s of these |
| `gateway_failovers_total` | counter | `from_provider`, `to_provider` | requests moved to the next provider |
| `gateway_provider_up` | gauge | `provider` | 1 when the provider is not down or disabled. The breaker has its own gauge |
| `gateway_breaker_open` | gauge | `provider` | 1 when its breaker is open |
| `gateway_usage_slots_held` | gauge | none | requests in flight holding a place for their usage row; 0 when idle |
| `gateway_usage_rows_unwritten` | gauge | none | usage rows not yet in Postgres |
| `gateway_usage_rows_dropped_total` | counter | none | usage rows that Postgres rejected. A database that is down is retried and never counted here |
| `gateway_redis_errors_total` | counter | none | Redis calls that failed |
| `gateway_build_info` | gauge | `version` | always 1; the label is the running version |

When `METRICS_TOKEN` is set, `/metrics` needs `Authorization: Bearer <token>`. From outside Caddy answers 404, whatever the token.

## Alerts

The rules are in `monitoring/rules/`. On the server, Prometheus also loads Diablo's from its own repo.

| Alert | Fires when | For | Severity |
|---|---|---|---|
| `GatewayDown` | Prometheus cannot scrape the gateway | 1 min | critical |
| `ProviderDown` | a real provider is down or disabled | 2 min | warning |
| `BreakerOpen` | the breaker of a real provider is open | 1 min | warning |
| `ErrorRate` | over 5% of the requests ended in an error, without the example traffic | 5 min | critical |
| `RefusalRate` | more than 1 request per second is refused | 10 min | warning |
| `RedisErrors` | Redis calls fail | 2 min | warning |
| `UsageRowsDropped` | a usage row was dropped | none | warning |
| `UsageBacklog` | over 800 rows wait for Postgres (new requests are refused at 1000) | 2 min | warning |
| `TargetDown` | an exporter, Caddy or a part of the monitoring cannot be scraped | 3 min | warning |
| `LogLinesDropped` | Alloy could not deliver lines to Loki | 5 min | warning |
| `HostDiskFilling` | less than 15% of the disk is free | 10 min | warning |
| `HostDiskAlmostFull` | less than 5% of the disk is free | 5 min | critical |
| `HostMemoryLow` | less than 10% of the memory is available | 10 min | warning |
| `HostHighLoad` | the load is more than twice the number of CPUs | 15 min | warning |
| `ContainerRestarting` | the same container restarted twice in 15 minutes | 2 min | critical |
| `ContainerOutOfMemory` | a container was killed at its memory limit | none | critical |
| `ContainerMemoryNearLimit` | a container uses over 90% of its limit | 10 min | warning |
| `PostgresDown` | the exporter cannot log in to Postgres | 1 min | critical |
| `PostgresConnectionsHigh` | over 80% of the connections are in use | 5 min | warning |
| `RedisDown` | the exporter cannot reach Redis | 1 min | critical |
| `RedisMemoryHigh` | Redis uses over 128 MB; it starts to drop keys at 192 MB | 10 min | warning |
| `SiteDown` | a public `/ready` does not answer 200 | 2 min | critical |
| `SiteSlow` | a public `/ready` takes over 2 s | 10 min | warning |
| `CertificateExpiring` | a certificate expires in less than 14 days | 1 h | warning |
| `BackupStale` | the last good dump of either app is more than 26 hours old (one is made every night) | 30 min | warning |

`SiteDown` waits 2 minutes, so a short gap does not fire it. `ContainerRestarting` counts restarts of the same container, and a deploy makes a new one, so a crash loop fires it and a deploy does not.

Alertmanager groups alerts that start together, and repeats one that stays every 4 hours, or every hour when it is critical. When the cause is firing, it mutes the symptoms: `GatewayDown` mutes `ProviderDown`, `BreakerOpen`, `ErrorRate` and `RefusalRate`, `PostgresDown` mutes `PostgresConnectionsHigh` and `UsageBacklog`, `RedisDown` mutes `RedisMemoryHigh` and `RedisErrors`, and `HostDiskAlmostFull` mutes `HostDiskFilling`.

Alerts show on the Alertmanager and Prometheus pages. To send them to a webhook as well, set `ALERT_WEBHOOK_URL` in `.env` and change the root receiver from `none` to `webhook` in `monitoring/alertmanager/alertmanager.yml`.

## Logs

`docker logs` shows one container at a time and forgets a container when a deploy replaces it. So Alloy reads the logs of every container of the two Compose projects and sends them to Loki.

- **Labels are only `project`, `service` and `level`.** Loki stores every combination of labels as its own stream, so a request id as a label would make thousands of small ones. It stays inside the line and is searched there.
- **One request across both apps.** Diablo sends its request id to the gateway in `X-Request-Id`, and both log it. On the **Logs** dashboard I paste the id and see the lines of both in order.
- **Only what helps to find a problem.** All lines of the two apps, but only warnings and errors of the databases, Caddy and the monitoring itself.
- **Limits.** Loki deletes after 3 days. It has no limit in bytes, so I also cap what it accepts at 1 MB per second.
- **The Docker socket.** Alloy needs it to find the containers and read their logs. Whoever controls Alloy could start a container through it, which is as good as root on the server. I accept that, because Alloy publishes no port and its version is pinned. The alternative is a proxy that lets only read calls through.

## The public overview

https://gateway-raghav.duckdns.org/grafana opens one Grafana dashboard for everybody: whether the sites are up, 7 day availability, requests, failovers, errors, the time the gateway adds, CPU, memory and disk of the server, container memory against its limit, and backup age. Request numbers include my tests and the example traffic, and the page says so.

- **Why not anonymous login.** Anonymous visitors in Grafana can send any query to any data source, logs included. A shared dashboard only runs the queries stored in it: the visitor sends a panel number, not a query.
- **What Caddy lets through.** That one page, its scripts and its stored queries. Everything else under `/grafana` is 404, the login included. Caddy also removes `Authorization` and `Cookie`, so a stolen admin password is useless from outside.
- **Load.** Prometheus runs at most 4 queries at once and stops one after 20 s or 5 million samples. Prometheus and Grafana may each use half a CPU of the two, so a flood makes this page slow, while the gateway keeps its own CPU and memory.
- **Repeatable.** The dashboard is `monitoring/grafana/public/overview.json`, and after each deploy `scripts/public_dashboard.py` puts it into Grafana and shares it under a fixed address. To take it offline, remove the `/grafana` part of the `Caddyfile` and deploy.

## Dashboards

Four dashboards are JSON files in `monitoring/grafana/dashboards/`, plus Diablo's from its own repo. They cannot be edited in Grafana; changes go through git.

- **LLM gateway:** requests and errors by alias and provider, added latency, time to first token, tokens, refusals, failovers, breakers, the usage queue.
- **Logs:** lines by level and by service, recent warnings and errors, and the search for one request id.
- **Host and containers:** whether the server, a container, a database or Caddy is under pressure.
- **Availability and latency (SLO):** 7 day availability of the public sites, how much of the error budget for a 99.5% target is left, the share of requests with less than 100 ms added, and the days left on each certificate.

## How to open it

One SSH tunnel from a laptop reaches all three pages:

```bash
ssh -L 3001:localhost:3001 -L 9090:localhost:9090 -L 9093:localhost:9093 <user>@<host>
```

- Grafana: http://localhost:3001/grafana/ (user `admin`, password `GRAFANA_ADMIN_PASSWORD` from `.env`; it reads that variable only on its first start, later use `docker compose exec grafana grafana cli admin reset-admin-password ...`)
- Prometheus: http://localhost:9090 (`/targets` for scrape health, `/alerts` for alerts)
- Alertmanager: http://localhost:9093

## How it is checked

- **In CI**, on each push, every config is validated ([DEPLOYMENT.md](DEPLOYMENT.md#from-push-to-live)). The rule unit tests (`monitoring/rules/tests/`) feed made-up numbers, such as a disk at 10% free or a crashing container, into the real alert rules, and check that the alert fires after its waiting time and not before.
- **On my laptop**, `tests/monitoring/run.sh` starts the real Caddy, Grafana, Prometheus, Loki and Alloy. It checks that the public page and every panel answer through Caddy, that the other Grafana paths it tries are 404 there, also with the admin login, and that a log line arrives in Loki with only the three labels. It downloads several large images, so it does not run in CI.
- **On the server**, after the deploy that added this stack (2026-12-22), I checked that every Prometheus target was up and every rule group loaded, that both probes answered, that cAdvisor named every container of both apps, that a backup run showed up as a metric 20 seconds later, and that from my laptop the ports 9090, 9093, 3001, 9180, 9100 and 8080 did not answer.
