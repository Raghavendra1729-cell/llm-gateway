# Deploy and monitor

One document for putting the gateway on a public host and watching it. Running it on a laptop, connecting it to the other two projects, and fixing things are in [`RUNBOOK.md`](RUNBOOK.md).

The gateway is live at https://gateway-raghav.duckdns.org on one Oracle Cloud Always Free ARM VM (Ubuntu 24.04), with a real Let's Encrypt certificate, and Diablo runs next to it through the same Caddy. I deployed it by running `scripts/deploy.sh` on the VM over ssh, and I used `scripts/vm-setup.sh` to set the VM up. The deploy workflow (`deploy.yml`) has not run yet: the repository variable `DEPLOY_ENABLED` is not set, so every deploy run is skipped. The `ci` workflow has run and passes. Before the VM I ran the Dockerfile, the Compose files, and `scripts/deploy.sh` against a throwaway clone with `SITE_ADDRESS=localhost` (a first deploy, a second deploy, and a deliberately broken commit that rolled back).

## 1. Before you deploy

Checklist. Do all of it before the first `up`.

- [ ] `ADMIN_KEY`: the dashboard has one login, this key. It must be at least 32 characters, or the admin API stays off (503 `admin_disabled`) and the gateway logs `admin API off` at startup. Generate it:

      python3 -c "import secrets; print(secrets.token_urlsafe(32))"

- [ ] `METRICS_TOKEN`: same command. When it is empty, `/metrics` is open and the gateway logs a warning at startup.
- [ ] `POSTGRES_PASSWORD` and `REDIS_PASSWORD`: letters and digits only, because they are put into the connection URLs. `openssl rand -hex 24` works. `docker-compose.prod.yml` refuses to start without both. Postgres only reads its password when the data volume is first created, so set it before the first start.
- [ ] `KEY_CACHE_SECRET`: signs the names of cached key records in Redis. If it is empty, each process makes a random one, which is fine for one process. Set it (same command) when more than one gateway process shares one Redis, so they find each other's entries and revocation markers.
- [ ] `HF_TOKEN`: only if Hugging Face should be on. Without it the `hf` provider is unconfigured and skipped.
- [ ] `SITE_ADDRESS`: the host name Caddy serves, for example `<vm ip>.sslip.io` (a free name that resolves to that IP). The prod file refuses to start without it.
- [ ] `TRUST_X_FORWARDED_FOR`: nothing to set. `docker-compose.prod.yml` forces it to `true` for the gateway, because Caddy is always in front there (the reason is in "Deploying with the dashboard" below).
- [ ] HTTPS only. Do not publish port 8100 to the internet, only Caddy's 443 (and 80 for the certificate).
- [ ] `.env` has mode 600. The file is never committed.

Ports. With `docker-compose.prod.yml` Postgres, Redis, the gateway and the mocks have no `ports:`. Only Caddy publishes 80 and 443. Prometheus and Grafana, when the monitoring file is added, stay on 127.0.0.1 and do not go through Caddy. Open 22 from my IP only. Without the prod file (the local file alone) everything is published on 127.0.0.1 only, and `GATEWAY_BIND=0.0.0.0` opens the gateway port to the network.

What `docker-compose.prod.yml` changes: it refuses to start until `.env` has `POSTGRES_PASSWORD`, `REDIS_PASSWORD` and `SITE_ADDRESS`, publishes no port on the host except Caddy's, drops the `host.docker.internal` entry, and leaves the mocks out (they only start with `--profile mocks`). It also removes the gateway's wait for the mocks, sets `TRUST_X_FORWARDED_FOR=true`, tags the gateway image `gateway-local:${GATEWAY_TAG:-local}`, and turns on log rotation for every service. `CADDY_HTTP_PORT` and `CADDY_HTTPS_PORT` change Caddy's host ports (default 80 and 443); I only change them to test on a laptop.

The prod file also puts Caddy, and only Caddy, on a second Docker network called `edge` (`EDGE_NETWORK` renames it), and mounts the folder `caddy-sites/` (`CADDY_SITES_DIR` moves it) read-only into Caddy. The `Caddyfile` ends with `import /etc/caddy/sites/*.caddy`, so any file ending in `.caddy` in that folder adds another site to the same Caddy. That is how Diablo gets its own host name on this VM without a second Caddy fighting for ports 80 and 443 (Diablo's `docs/DEPLOY.md` has its side).

The gateway is not on `edge`. The prod file forces `TRUST_X_FORWARDED_FOR=true`, so any container that could reach the gateway directly could send a made-up `X-Forwarded-For` and dodge the admin login limiter. Diablo instead calls the gateway through a second, internal listener in the `Caddyfile`, `http://caddy:8081/v1`. No host port is published for it, `/metrics` answers 404 on it as on the public one, and Caddy overwrites `X-Forwarded-For` with the address it saw, so the gateway sees Diablo's own address. It uses `flush_interval -1`, so streamed answers are passed on as they arrive. The folder can be empty, which is how the gateway runs alone: Caddy logs a warning that no file matched and carries on. `caddy-sites/*.caddy` is in `.gitignore`.

## 2. Image scan with Trivy

What CI does. Two jobs in `.github/workflows/ci.yml` use the Trivy action, pinned by commit (v0.36.0), with severity `HIGH,CRITICAL`, `exit-code: "1"` and `ignore-unfixed: true`:

- `image` runs `docker build -t gateway:ci .` and scans `gateway:ci`.
- `trivy-repo` scans the checkout (`scan-type: fs`, `scanners: vuln,secret,misconfig`): the dependency lockfiles (`requirements.txt`, `admin-ui/package-lock.json`), any secret committed in a file, and the Dockerfile.

So a job fails on a high or critical finding that has a fix available; findings without a fix are not reported. The misconfiguration scanner only reads the Dockerfile here. It does not read the Compose files, the Caddyfile or the workflow files, so those are not covered by any scan. Nothing scans the mock image. There is no `.trivyignore` in the repo because nothing needs one yet.

New CVEs appear without any commit, so `.github/workflows/security-scan.yml` runs both scans again every Monday (and on demand from the Actions tab) on `main`. A failed scheduled run emails whoever last changed the cron line.

Run the same scans locally. The image scan needs Trivy installed (it is not a Python dependency); the repo scan can use Trivy's Docker image. Run the repo scan in a fresh clone, because it also reads an `.env` or `.venv` in the folder you run it from:

    docker compose build gateway
    trivy image --severity HIGH,CRITICAL --ignore-unfixed --exit-code 1 gateway-local   # the name the compose file builds
    docker run --rm -v "$PWD":/repo aquasec/trivy:latest fs --scanners vuln,secret,misconfig \
      --severity HIGH,CRITICAL --ignore-unfixed --exit-code 1 /repo

`trivy image gateway-local` without flags shows every severity, including findings without a fix. Use that to see what is coming.

What to do with a finding:

1. If it is in the base image (`python:3.13-slim`, `node:24-alpine`, `postgres:16-alpine`, `redis:7-alpine`), rebuild with `--pull` to get the newest tag, or bump the tag.
2. If it is a Python or npm dependency, bump it in `requirements.txt` or `admin-ui/package.json`, run the tests, and rebuild.
3. If it cannot be fixed and does not apply to how I use the package, record an accepted risk. Create `.trivyignore` in the repo root (it does not exist yet), one id per line, with a reason and a date:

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
| `gateway_refused_total` | counter | `reason` | every refusal by `error.code`: the three above plus the 503s `limiter_unavailable` and `usage_backlog_full` |
| `gateway_failovers_total` | counter | `from_provider`, `to_provider` | requests moved to the next provider |
| `gateway_provider_up` | gauge | `provider` | 1 when the provider can take traffic |
| `gateway_breaker_open` | gauge | `provider` | 1 when its breaker is open |
| `gateway_usage_slots_held` | gauge | none | requests in flight holding a place for their usage row; 0 when idle |
| `gateway_usage_rows_unwritten` | gauge | none | usage rows queued or being written, not yet in Postgres |
| `gateway_redis_errors_total` | counter | none | Redis calls that failed |

There is no total-latency histogram and no Postgres metric. `gateway_rate_limited_total` counts only 429s; the 503 refusals (`limiter_unavailable`, `usage_backlog_full`) are in `gateway_refused_total`, which I added later, so it has no history before that. They are also on the dashboard's refused page and `/admin/refusals`.

Protection: when `METRICS_TOKEN` is set, the request needs `Authorization: Bearer <token>`; the check is a constant-time compare, and a missing or wrong token gets 401 `invalid_api_key`. When it is empty, `/metrics` answers anyone, and the gateway logs a warning at startup. Check it works:

    curl -s -o /dev/null -w '%{http_code}\n' http://gateway:8100/metrics                                 # 401 when the token is set
    curl -s -H "Authorization: Bearer $(cat monitoring/metrics_token)" http://gateway:8100/metrics | head -3

(Run these from a container on the Compose network, since the prod file publishes no port; for example `docker compose exec gateway python -c ...` or from the Prometheus container.)

The proxy should not expose `/metrics`: it shows traffic volume, provider names and failure patterns, and the token is the only thing between that and the internet. Prometheus reaches it inside the Compose network at `gateway:8100`, so the public side does not need it. The `Caddyfile` in the repo answers 404 for `/metrics` and anything under it.

## 4. Prometheus

It is in the repo: `monitoring/prometheus.yml`, `monitoring/alerts.yml` and the service in `docker-compose.monitoring.yml` (a Compose override, image `prom/prometheus:v2.55.1`, published on `127.0.0.1:9090` only; change the host port with `PROMETHEUS_PORT`).

The `gateway` job scrapes `gateway:8100/metrics` every 15 s and reads the bearer token from a file, so no secret is in the repo. Create the file from `.env` before the first start, without printing it (no trailing newline, mode 600). With `METRICS_TOKEN` empty, as locally, the file is empty and the gateway ignores the header:

    grep '^METRICS_TOKEN=' .env | cut -d= -f2- | tr -d '\n' > monitoring/metrics_token
    chmod 600 monitoring/metrics_token
    touch monitoring/diablo_token

`monitoring/metrics_token` and `monitoring/diablo_token` are in `.gitignore`. Compose needs both files to exist.

Start it, locally:

    docker compose -f docker-compose.yml -f docker-compose.monitoring.yml up -d prometheus grafana

In production, add the prod file (`-f docker-compose.yml -f docker-compose.prod.yml -f docker-compose.monitoring.yml`); `scripts/deploy.sh` does this itself when `GRAFANA_ADMIN_PASSWORD` is set in `.env`, and it also writes `monitoring/metrics_token` from `METRICS_TOKEN`. Add `--no-deps` if the other services are already running and should not be touched. Open `http://localhost:9090/targets`; `gateway` should be UP.

Two optional jobs scrape my other projects when they run on the same machine: `sasta` (Sasta Ollama, port 8000, through `host.docker.internal`) and `diablo`. A job whose project is not running is just shown as DOWN; nothing else depends on it. Diablo's `/metrics` answers 404 without a key, so its job sends the contents of `monitoring/diablo_token` as a bearer token (Diablo's own `METRICS_TOKEN`, which opens only its `/metrics`; the admin key is never given to Prometheus). The `diablo` job reads its target from `monitoring/diablo_targets.yml`, which is `host.docker.internal:8200` for Diablo running on my laptop. On the VM `scripts/deploy.sh` adds `docker-compose.monitoring.prod.yml`, which joins Prometheus to a third network, `monitor` (`MONITOR_NETWORK` renames it), and mounts `monitoring/diablo_targets.prod.yml` (`diablo:8200`) over it. Only Prometheus and Diablo's app are on `monitor`; Prometheus has no login, so it is not on `edge`. Diablo's deploy script writes its `METRICS_TOKEN` into `monitoring/diablo_token` here, with mode 600. The `sasta` job makes no sense on the VM and stays DOWN there. On the VM the same prod file also loads Diablo's alert rules (`$DIABLO_DIR/monitoring/alerts.yml`, mounted as `/etc/prometheus/rules.d/diablo.yml`) and its Grafana dashboard (`$DIABLO_DIR/monitoring/grafana/dashboards`, mounted under `/etc/grafana/dashboards/diablo`); `DIABLO_DIR` defaults to `/srv/diablo`. The empty `monitoring/grafana/dashboards/diablo/` folder in the repo is only the mount point. I checked the merged Compose config and the Prometheus config with `promtool` (it accepts both rule files, 7 gateway rules and 9 from Diablo); I have not seen the `diablo` target come UP, and I have not seen Diablo's rules or dashboard load on the VM; that change is not deployed yet.

`monitoring/alerts.yml` has these rules. Every metric name exists in section 3. `alertmanager` is not set up, so the alerts only show on the Prometheus Alerts page until something sends them out. I checked the file with `promtool check rules` and `promtool check config` from the `prom/prometheus` image.

| Alert | Fires when |
|---|---|
| `GatewayDown` | the scrape of the gateway fails for 1 minute |
| `ProviderDown` | `gateway_provider_up` is 0 for 2 minutes |
| `BreakerOpen` | `gateway_breaker_open` is 1 for 1 minute |
| `ErrorRate` | more than 5% of finished requests end in an error status for 5 minutes |
| `RefusalRate` | more than 1 refusal per second for 10 minutes (`gateway_refused_total`) |
| `RedisErrors` | any Redis error rate for 2 minutes |
| `UsageBacklog` | unwritten usage rows above 800 for 2 minutes (the default `USAGE_BUFFER_MAX` is 1000; change 800 if it changes) |

There is no direct Postgres metric. A Postgres outage shows up as `UsageBacklog`; `GET /ready` names it too.

## 5. Grafana

Also in the repo, in the same override: `grafana/grafana:11.3.1` on `127.0.0.1:3001` (`GRAFANA_PORT` changes it; 3000 is often taken). The data source and the dashboard are provisioned from `monitoring/grafana/` and mounted read-only, so there is nothing to click together. Data lives in the named volumes `promdata` and `grafanadata`. Anonymous access and sign-up are off.

Log in as `admin` with `GRAFANA_ADMIN_PASSWORD` from `.env`. If it is empty the password is `admin-local`; that default is acceptable only because the port is bound to 127.0.0.1. On a public host the variable must be set: the override cannot enforce it, because it also has to work locally, so I check it by hand. Grafana only reads the variable on its first start; later changes need `docker compose exec grafana grafana cli admin reset-admin-password ...`.

![The LLM gateway dashboard](images/grafana.png)

The dashboard "LLM gateway" (`monitoring/grafana/dashboards/llm-gateway.json`, refresh 15 s) has: requests per second by status, gateway added latency p50 and p99, time to first token p50 and p99 by provider, tokens per second, refused per second (429 only, and all reasons), failovers, provider up, breaker open, usage slots held and unwritten rows, and Redis errors. A collapsed row at the bottom has the Sasta Ollama panels (requests, tokens, active and waiting, time to first token) and the Diablo ones (model calls by provider and outcome, fallbacks); they are empty when those targets are down. The metric names for those two come from reading their code (`sasta_*` is written by hand in Sasta's `services/prometheus.py`, `diablo_llm_calls_total` and `diablo_llm_fallback_total` from `prometheus_client`).

The dashboard file is read-only in Grafana. To change it, edit the JSON and restart Grafana, or edit in the UI and export it back.

Diablo's app container shares the `monitor` network with Prometheus, so Diablo (or anyone who gets code running inside it) can open Prometheus's web API at `prometheus:9090`, which has no login. I accepted that. Prometheus holds metrics only: counters and gauges whose labels are alias, provider, status, token direction, refusal reason and error code names (gateway) and tool, result, outcome, reply kind and the build version (Diablo). I read the metric definitions in both repos and none has a key, token, prompt, address or visitor id as a label. The bearer token files are mounted into Prometheus, but its API only shows the file path, not the contents. Prometheus is not started with `--web.enable-lifecycle` or `--web.enable-admin-api` in any Compose file here, so the API is read-only: nobody can reload the config, delete series or take snapshots through it. The other way would have been a proxy in front of Prometheus, or a published host port, which is more to run and more to get wrong than a read-only metrics API on a network with one other container. Caddy, the gateway, Postgres, Redis and Qdrant are not on `monitor`, and Prometheus publishes only `127.0.0.1:9090`.

Prometheus and Grafana must not be published to the internet. Both are bound to 127.0.0.1. Prometheus has no login at all. On a server I reach them with `ssh -L 9090:127.0.0.1:9090 -L 3001:127.0.0.1:3001 <host>`. If I ever want Grafana reachable from anywhere, it goes behind Caddy with its own login, never as a published port.

### Which providers run on the VM

The VM uses `providers.prod.yaml`, which lists only the hosted Hugging Face router (`main` and `small` both go there). `providers.yaml` also lists Sasta Ollama (my Mac) and the two mocks; on a VM those would show as down in Grafana and keep `ProviderDown` firing. To show failover on the VM anyway, put `PROVIDERS_FILE=providers.yaml` in `.env` and start the mocks with `--profile mocks`, then stop one and watch the dashboard; set it back afterwards. I checked that `providers.prod.yaml` loads with the gateway's own loader and that `docker compose config` shows the setting; I have not started the stack with it.

## 6. Deploy steps

The deploy is `scripts/deploy.sh <commit>` on the VM. GitHub Actions runs it over ssh (`.github/workflows/deploy.yml`), and I can run it by hand the same way.

**One-time, VM.**

1. Create the Oracle VM (Ubuntu 24.04, ARM). I want to do this with Terraform; not written yet. In the Oracle console allow ingress on 80 and 443 in the subnet's security list, and 22 from my IP only. Point a name at the VM; the free `<ip>.sslip.io` works, and the name has to resolve before the first start or the certificate fails.
2. Run `scripts/vm-setup.sh` over ssh as the normal user: `REPO_URL=https://github.com/<owner>/<repo>.git bash vm-setup.sh` (copy the file over first, or paste it, since the repo is not on the VM yet). It installs Docker Engine and the compose plugin from Docker's apt repository, adds the user to the `docker` group, opens 80 and 443 in the iptables rules the Oracle image ships with and saves them, creates a 2 GB swap file, creates `/srv/gateway` and clones the repo there. Running it twice does nothing the second time. Log out and in again afterwards so the docker group applies. I used it to set up the VM.
3. `vm-setup.sh` also creates the Docker networks `edge` and `monitor` (shared with Diablo, see sections 1 and 4). `deploy.sh` creates them too if they are missing, so running either one first is fine.
4. Create `/srv/gateway/.env` from `.env.example` and `chmod 600` it. Values the prod setup needs:

   | Name | Value |
   |---|---|
   | `SITE_ADDRESS` | the host name, for example `1.2.3.4.sslip.io` |
   | `ADMIN_KEY` | 32+ characters (section 1) |
   | `METRICS_TOKEN` | random string (section 1) |
   | `POSTGRES_PASSWORD`, `REDIS_PASSWORD` | letters and digits only |
   | `HF_TOKEN` | only if Hugging Face should be on |
   | `KEY_CACHE_SECRET` | only if more than one gateway process shares Redis |
   | `GRAFANA_ADMIN_PASSWORD` | only if Prometheus and Grafana should start; setting it is what turns the monitoring file on |

   `deploy.sh` stops if `.env` is missing or its mode is not 600.

**One-time, GitHub.** Create an environment called `production` and put these in it:

| Kind | Name | Value |
|---|---|---|
| secret | `DEPLOY_HOST` | the VM's address |
| secret | `DEPLOY_USER` | the ssh user |
| secret | `DEPLOY_SSH_KEY` | private key whose public half is in the VM user's `authorized_keys` |
| secret | `DEPLOY_KNOWN_HOSTS` | the VM's host key line, from `ssh-keyscan -t ed25519 <host>`; compare its fingerprint with the one the Oracle console or the VM shows before saving it |
| repository variable (not in the environment) | `DEPLOY_ENABLED` | `true` once the VM and the four secrets are in place; until then the deploy workflow skips instead of failing |
| variable | `PUBLIC_URL` | `https://<SITE_ADDRESS>`, no trailing slash |

The workflow connects with `StrictHostKeyChecking=yes` against that pinned host key, so a changed key makes it fail instead of trusting the new one.

**Every deploy.**

- Push to `main`. When the `ci` workflow finishes green for that push, `deploy.yml` starts. It can also be started by hand from the Actions tab (only from `main`, and without waiting for CI). Two deploys never run at once.
- The workflow writes the key to a temporary file with mode 600, runs `cd /srv/gateway && scripts/deploy.sh <sha>` on the VM, deletes the file, then checks the public URL: `/health` and `/ready` must answer 200 and `/metrics` must answer 404.
- By hand on the VM: `cd /srv/gateway && scripts/deploy.sh <sha>`. Add `--check-proxy` to also ask Caddy on the VM itself (needs a real host name in `SITE_ADDRESS`).

What `deploy.sh` does, in order:

1. Refuses to start if `.env` is missing or its mode is not 600, if the argument is not a hex sha, or if tracked files have local changes. It never prints values from `.env`.
2. Records the tag of the gateway image that is running and healthy. On a first deploy there is none, and the rollback step is skipped.
3. `git fetch`, then checks out the commit (detached) and sets `GATEWAY_TAG` to its short sha.
4. `docker compose build`, then `up -d` with `docker-compose.yml` and `docker-compose.prod.yml`, plus `docker-compose.monitoring.yml` and `docker-compose.monitoring.prod.yml` when `GRAFANA_ADMIN_PASSWORD` is set in `.env`. If the `Caddyfile` changed it recreates the Caddy container, because a checkout replaces the file and the container would keep the old one.
5. Waits up to 120 s (`WAIT_SECONDS`) for the gateway container to be healthy; a container that is restarting or exited fails at once.
6. Smoke test from inside the gateway container (the prod file publishes no gateway port): `/health`, `/ready` and `/v1/status` must answer 200, and the startup log must say `admin API on` with `trust_x_forwarded_for` true.
7. If any step from 4 on fails, it checks out the previous commit, starts the previous image tag with `--no-build`, waits for it and runs the smoke test again, then exits non-zero either way.

The local dry run used a throwaway clone with `SITE_ADDRESS=localhost` and Caddy on ports 18080 and 18443. The first deploy passed. A second commit changed `Caddyfile`, and Caddy was recreated. A third commit made the gateway container exit; the script reported the failure, started the second image again, and `/health` answered 200 and `/metrics` 404 through Caddy afterwards. Prometheus and Grafana were also started once through the `GRAFANA_ADMIN_PASSWORD` switch. The dry run did not cover a real certificate, the ssh step or the Oracle firewall; the VM has a real certificate and was deployed over ssh since.

To check the Compose files without starting anything: `docker compose -f docker-compose.yml -f docker-compose.prod.yml config -q` (it fails when a password or `SITE_ADDRESS` is missing from `.env`).

### Smoke test

    curl https://<host>/health                      # {"status": "ok"}
    curl https://<host>/ready                       # 200 only when Redis and Postgres both answer
    curl https://<host>/v1/status                   # providers, healthy, last seen
    curl -i https://<host>/metrics                  # 404 through Caddy

`deploy.sh` and the workflow already run these checks. To look by hand on the VM:

    docker compose logs gateway | grep "admin API"  # "admin API on", trust_x_forwarded_for true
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
2. Serve it over HTTPS only. The key travels in a header on every admin call, so plain HTTP would show it to anyone on the path. Caddy gets a certificate on its own; do not publish port 8100 to the internet, only Caddy's 443.
3. `TRUST_X_FORWARDED_FOR` is `true` in `docker-compose.prod.yml` and wins over `.env`, because failed logins are limited per client address and behind Caddy every request comes from Caddy's address: with it off, all visitors share one bucket and anyone can lock the dashboard. It has to stay `false` when nothing sits in front (the local file alone): then the header is ignored, otherwise any caller could send a new address with every guess. Caddy replaces the header with the address it saw, and the gateway reads only the last entry.
4. `deploy.sh` checks that `docker compose logs gateway | grep "admin API"` says `admin API on` with `trust_x_forwarded_for` true, and fails the deploy otherwise.

After 10 wrong keys from one address, every admin call from it gets 429, even with the right key, until attempts refill (one per minute, so at most 10 minutes after the wrong keys stop). The dashboard shows how long to wait. This is a trade-off I accept: someone on the same network as me can lock me out for that long. The long random key is what really protects the dashboard; the limit is a second layer. If I am locked out and cannot wait: `docker compose exec redis redis-cli del rl:admin:<my address>`. When `REDIS_PASSWORD` is set, Redis refuses that without the password: `docker compose exec redis redis-cli -a <password> del rl:admin:<my address>`. To keep the dashboard off the internet entirely, add a matcher for `/admin*` and `/dashboard*` that answers 404 for every address except mine (`not remote_ip <my ip>`) to the `Caddyfile`; I do not, because I log in from different networks.

### Rollback

Every deploy builds the gateway image as `gateway-local:<short sha>`, and the old tags stay on the host, so a rollback does not rebuild anything. `deploy.sh` does it by itself when the new version does not become healthy or fails the smoke test: it checks out the commit of the tag that was running and starts that tag with `--no-build`.

By hand, if a deploy passed but the new version turned out bad (the previous tag is in `docker images gateway-local`):

    cd /srv/gateway
    git checkout --detach <previous sha>
    GATEWAY_TAG=<previous sha> docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --no-build

Add `-f docker-compose.monitoring.yml` if that is running. Code only: the schema is not rolled back, and I have not written down any migration that needs it. If the last deploy changed the database, restore the dump from the backup below as well. Old image tags are not removed by anything; `docker image prune` does not touch tagged images, so remove old `gateway-local` tags by hand when the disk fills (`docker rmi gateway-local:<sha>`), keeping the last few.

### Backups

Postgres holds keys and usage rows. The data is in the `pgdata` volume. Dump it (the service is `postgres`, user and database are both `gateway`):

    docker compose exec -T postgres pg_dump -U gateway -d gateway --format=custom > gateway-$(date +%F).dump

`-T` keeps the terminal out of the dump. No password is needed because the command runs inside the container. Copy the file off the VM. Restore into an empty database:

    docker compose exec -T postgres pg_restore -U gateway -d gateway --clean --if-exists < gateway-2026-12-15.dump

A scheduled dump is not in the repo yet. The deploy user cannot write to `/var/backups`, so use a folder it owns; create it once with `sudo mkdir -p /srv/backups && sudo chown ubuntu: /srv/backups`. The line for the VM's crontab, from the repo folder:

    15 3 * * * cd /srv/gateway && docker compose -f docker-compose.yml -f docker-compose.prod.yml exec -T postgres pg_dump -U gateway -d gateway --format=custom > /srv/backups/gateway-$(date +\%F).dump

I have not tested a restore yet. Do that once before relying on it.

Redis needs no backup. It holds only things that can be rebuilt: rate-limit buckets, the key cache (TTL `KEY_CACHE_TTL_S`), revocation markers and the admin login counters. Budgets rebuild from Postgres usage rows on the next request. A revoked key stays revoked after a Redis loss, because `active` is false in Postgres.

### Logs

Every log line is one JSON object on stdout (`docker compose logs gateway`). Fields: `ts` (UTC, milliseconds), `level`, `logger`, `msg`, `request_id`, plus any extra fields of that line. The access log of uvicorn is off; the gateway writes its own line instead.

- Request id: the `request_id` field. It is the client's `X-Request-Id` when that is valid, otherwise `req_` plus 12 hex characters. The response carries it back in `X-Request-Id`. Follow one request with `docker compose logs gateway | grep req_7f3a`.
- Chat request line: `"msg": "chat request"`, logger `gateway.access`, with `gateway_request_id`, `key_prefix`, `alias`, `provider`, `status`, `prompt_tokens`, `completion_tokens`, `failovers`, `ttft_ms`, `total_ms`, `gateway_ms`. Never the key, never the prompt.
- Admin action line: `"msg": "admin action"` with `action`, `target` and `client` (the address, see `TRUST_X_FORWARDED_FOR`). Find them with `docker compose logs gateway | grep "admin action"`.
- Level: `LOG_LEVEL` (default `INFO`).

The prod override sets the `json-file` driver with `max-size: 10m` and `max-file: 5` on every service (and the monitoring file does the same for Prometheus and Grafana), so each container keeps at most about 50 MB of logs. `docker compose logs` reads those files. There is no log collector, so logs older than that are gone. The local Compose file alone has no limit.

### What is not built yet

- Terraform for the VM.
- Alertmanager, so nothing sends an alert out.
- A Trivy scan of the mock image, and any scan of the Compose files, the Caddyfile and the workflows: Trivy's config scanner only reads the Dockerfile here.
- A registry: images are built on the VM, so a VM that is lost takes its old tags with it.
- A scheduled Postgres dump and a tested restore.
- A log collector.
- A run of the deploy workflow: `DEPLOY_ENABLED` is not set, so it is skipped.

## 7. Deployment strategy

How a commit gets onto the VM and what protects it on the way. This describes `scripts/deploy.sh` and `.github/workflows/deploy.yml` as they are written.

1. **What can start a deploy.** `deploy.yml` runs when `ci` finishes successfully for a push to `main` in this repo, or by hand from `main`. A pull request or another branch never deploys. CI includes the tests, the image scan and the repo scan, so a commit that fails one of them is not deployed. The whole job is skipped until the repository variable `DEPLOY_ENABLED` is `true`.
2. **Secrets.** The job runs in the `production` environment, and the ssh key, host, user and pinned host key are secrets of that environment; the workflow token is read-only and the ssh connection uses `StrictHostKeyChecking=yes`. On the VM the application secrets live only in `/srv/gateway/.env`; `deploy.sh` refuses to run unless that file has mode 600, and it never prints a value from it. Rules on the environment itself (only `main`, a required reviewer) are settings in GitHub, not something the repo can enforce.
3. **One deploy at a time.** The `deploy` concurrency group has `cancel-in-progress: false`, so a second deploy waits for the first instead of cutting it off. The group is per repository, so a gateway deploy and a Diablo deploy can overlap on the VM.
4. **Build from the exact commit, on the VM.** The workflow passes the full commit sha of the CI run, not "latest main". `deploy.sh` fetches, checks that commit out and builds the image as `gateway-local:<short sha>`. The tag is how the running version is told apart from the previous one.
5. **Replace the container.** `docker compose up -d` recreates the gateway container with the new tag. Postgres and Redis keep running, and Caddy is recreated only if the `Caddyfile` changed. The build is finished before this step, so the gap is the container swap plus its start-up.
6. **Health gate.** The script waits up to 120 seconds (`WAIT_SECONDS`) for the container's health check to pass, and stops waiting early if the container exits or keeps restarting.
7. **Smoke test on the VM.** From inside the container: `/health`, `/ready` and `/v1/status` must answer 200 (each retried five times), and if the startup log has an `admin API on` line it must say `trust_x_forwarded_for` is true (the check is skipped when the admin API is off).
8. **Automatic rollback.** If the build, the start, the health gate or the smoke test fails, the script checks out the commit of the tag that was running before, starts that tag with `--no-build`, waits for health, runs the smoke test again and exits non-zero either way, so the workflow run is red. On a first deploy nothing was running, so there is nothing to roll back to.
9. **Public check.** When the script succeeds, the workflow calls the public URL: `/health` with retries, `/ready`, and `/metrics` must answer 404. This check goes through Caddy and TLS, which the checks in step 7 do not. If it fails the run is red, but it does not roll back; only the script rolls back.
10. **Scans.** The image and the repo files are scanned on every push in CI and again every week (section 2).

### What this is not

- It is not zero downtime and not blue/green. There is one VM and one gateway container. While the old container is stopped and the new one is not healthy yet, requests through Caddy fail. I have not measured how long that is; it is the start-up time of the app.
- There is no registry. Images are built on the VM, so a rollback only works while the previous `gateway-local:<sha>` is still on the disk. Nothing removes old tags, but if I delete one or lose the VM, the way back is to check out the old commit and rebuild by hand. The build also uses the VM's CPU and memory while the gateway is serving.
- There is no canary. Every request goes to the new version as soon as it is up.
- Rollback is for code. A schema change is not undone (section 6, Rollback).

### What I would change with more than one machine

- Build the image once in CI and push it to a registry, then deploy it by digest. Every machine runs the same bytes, and a rollback means deploying the previous digest, not hoping an old tag is still on a disk.
- Put the machines behind a load balancer and bring the new version up next to the old one: blue/green (switch all traffic after the new set passes its checks, keep the old set for a quick switch back) or canary (send a small share, compare error rate and latency from `/metrics`, then widen).
- Write database migrations so the old code still works on the new schema (add first, remove later), because during a rollout both versions run against the same database and a code rollback cannot undo a migration.
