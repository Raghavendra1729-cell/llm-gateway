# Deployment

How a commit of this repo gets onto the VM, how it comes back off, and what I did and did not test. The app itself is in [ARCHITECTURE.md](ARCHITECTURE.md), monitoring is in [OBSERVABILITY.md](OBSERVABILITY.md), day-to-day running (backups, logs, failures) is in [OPERATIONS.md](OPERATIONS.md), and why I chose this way is in [DECISIONS.md](DECISIONS.md#deployment).

This repo owns the shared half of the VM: Caddy, the monitoring stack (Prometheus, Grafana, Alertmanager and exporters), `scripts/vm-setup.sh` and `ops/vm-deploy`, the script that both apps' deploy keys run. Diablo's side (its own pipeline, image, settings and backups) is in its repo: [DEPLOYMENT.md](https://github.com/Raghavendra1729-cell/Diablo/blob/main/docs/DEPLOYMENT.md).

## Links

- Live site (public example dashboard): https://gateway-raghav.duckdns.org
- Running version: https://gateway-raghav.duckdns.org/v1/status
- Health: https://gateway-raghav.duckdns.org/health and https://gateway-raghav.duckdns.org/ready
- CI and deploy runs: https://github.com/Raghavendra1729-cell/llm-gateway/actions
- Container image: https://github.com/Raghavendra1729-cell/llm-gateway/pkgs/container/llm-gateway
- Diablo, the app that calls this gateway: https://diablo-raghav.duckdns.org (code: https://github.com/Raghavendra1729-cell/Diablo)

## Environment

One Oracle Cloud Always Free VM in the Hyderabad region: VM.Standard.A1.Flex, 2 OCPU, 12 GB RAM, 50 GB boot volume, Ubuntu 24.04 on arm64, Docker 29 and Compose 5.8, a 2 GB swapfile. The account is on Pay As You Go only to avoid "out of capacity" errors. A quota policy called `free-tier-only` caps the A1 shape at 4 cores and 24 GB and block storage at 200 GB, and sets paid compute shapes to zero, and a budget alert exists. Whether Oracle reclaims an almost idle instance on a Pay As You Go account is something I have not verified.

| Thing | Value |
|---|---|
| Public host names | https://gateway-raghav.duckdns.org (this gateway) and https://diablo-raghav.duckdns.org (Diablo). DuckDNS, free |
| TLS | One Caddy (2.11.9, pinned in `docker-compose.prod.yml`) serves both names with Let's Encrypt certificates. They are stored in a Docker volume and Caddy renews them about 30 days before expiry. The current ones are valid until 2027-03-16; I have not seen a renewal. HTTP redirects to HTTPS. Headers: HSTS for one year, `nosniff`, a referrer policy, no `Server` header |
| Open ports | 22, 80, 443. From outside I checked that 3001, 9090, 5432, 6379, 6333, 8100, 8200 are closed. `/metrics` answers 404 on both public host names |
| Folders | `/srv/gateway` (this repo), `/srv/diablo` (Diablo), `/srv/deploy` (state files, deploy lock, `deploys.log`), `/srv/backups` (database dumps) |
| Compose project | `gateway`: gateway, Postgres 16.16, Redis 7.4.12, Caddy, Prometheus, Grafana, Loki, Alloy, Alertmanager, `blackbox-exporter`, `postgres-exporter`, `redis-exporter`, `node-exporter`, `cadvisor`. Files: `docker-compose.yml`, `docker-compose.prod.yml`, `docker-compose.monitoring.yml`, `docker-compose.monitoring.prod.yml` |
| Networks | `edge` (Caddy and Diablo only), `monitor` (Prometheus and Diablo only), and the project's own default network. The gateway is only on the default one |
| Image | `ghcr.io/raghavendra1729-cell/llm-gateway`, tags `sha-<commit>` and `main`. The package is public: an anonymous pull of `:main` worked |
| Providers | `providers.prod.yaml`: only the Hugging Face router. Sasta Ollama runs on my Mac and is not deployed |

The picture is under "Where it runs" in [ARCHITECTURE.md](ARCHITECTURE.md#where-it-runs). Diablo calls the gateway through Caddy's internal listener `http://caddy:8081/v1`, because the gateway trusts `X-Forwarded-For` and must only ever see the one Caddy writes.

What `docker-compose.prod.yml` changes compared with the local file: it refuses to start until `.env` has `POSTGRES_PASSWORD`, `REDIS_PASSWORD` and `SITE_ADDRESS`, publishes no host port except Caddy's 80 and 443, drops the `host.docker.internal` entry, leaves the mocks out (they only start with `--profile mocks`), sets `TRUST_X_FORWARDED_FOR=true`, uses `providers.prod.yaml`, runs the gateway with `cap_drop: [ALL]` and `no-new-privileges`, never pulls the gateway image itself (`pull_policy: never`, because `deploy.sh` does the pulling), and turns on log rotation for every service. Caddy also reads extra site files from `caddy-sites/*.caddy`; that is how Diablo gets its host name without a second Caddy fighting for ports 80 and 443.

## The pipeline

```mermaid
flowchart TD
  A["git push to main"] --> B["CI: tests, UI, checks, Trivy repo scan"]
  B -->|any fails| X1["nothing is pushed or deployed"]
  B --> C["image job on an arm64 runner: build once, Trivy on that image"]
  C -->|finding or build error| X1
  C --> D["push to ghcr.io, output the digest"]
  D --> E{"DEPLOY_ENABLED is true?"}
  E -->|no| X2["stop here, image is in the registry"]
  E -->|yes| F["deploy.yml: ssh with the deploy key"]
  F --> G["VM: vm-deploy, then scripts/deploy.sh"]
  G -->|pull fails or image is not this commit| X3["refused, production untouched"]
  G --> H["replace containers, wait for health, smoke test"]
  H -->|fails| R1["deploy.sh rolls back by itself, run is red"]
  H --> I["workflow checks the public URL for about 2 minutes"]
  I -->|fails| R2["workflow rollback step, run is red"]
  I --> J["verified live"]
```

1. **Push.** `git push` to `main`. `.github/workflows/ci.yml` also runs on pull requests, but only a push to `main` pushes an image or starts a deploy.
2. **Checks.** These run in parallel. `test`: ruff, `ruff format --check` and pytest with Postgres and Redis services. `ui`: lint, typecheck, vitest and the build of `admin-ui`. `checks`: shellcheck on `scripts/*.sh` and `ops/vm-deploy`, the deploy script tests (`tests/deploy/run.sh`, the real scripts against a fake `docker`), `docker compose config -q` on all four Compose files with dummy values, `promtool check config` (with both local and VM targets), `promtool test rules`, `amtool check-config`, and `caddy validate` on the `Caddyfile`. `trivy-repo`: Trivy on the repository (dependencies, secrets, Dockerfile misconfiguration). If any of them fails, nothing is pushed.
3. **Build once.** The `image` job waits for all four. It builds the image on a native arm64 GitHub runner (`ubuntu-24.04-arm`), because the VM is arm64, with `GIT_SHA` baked in. Then Trivy scans that exact image for fixed HIGH and CRITICAL findings.
4. **Push.** On a push to `main` it logs in to ghcr.io with the workflow token, pushes `sha-<commit>` and `main`, and outputs the image digest.
5. **Deploy job.** `ci.yml` calls `.github/workflows/deploy.yml` with the commit and the digest, but only on a push to `main` and only when the repository variable `DEPLOY_ENABLED` is `true`. `deploy.yml` can also be started by hand (see "Deploy and roll back by hand").
6. **ssh.** `deploy.yml` runs in the `production` environment (one deploy at a time, 30 minute timeout), checks its settings, and connects with this repo's own deploy key against a pinned host key (`StrictHostKeyChecking=yes`). The key can only run one forced command on the VM: `vm-deploy gateway`.
7. **Dispatcher.** `ops/vm-deploy` accepts only `deploy <40 hex sha> <image>`, `rollback` and `status`. It insists the image is `ghcr.io/raghavendra1729-cell/llm-gateway` by digest or by `sha-` tag, takes a per-app lock, fetches, requires the commit to be on `origin/main` and the working tree to be clean, checks the commit out (not for an older commit, see below) and starts `scripts/deploy.sh <sha> --image <image>`.
8. **deploy.sh.** In order:
   1. Takes a host-wide lock (`/srv/deploy/deploy.lock`, waits up to 900 s), so a gateway deploy and a Diablo deploy never overlap. It ignores HUP, so a dropped ssh session cannot kill it halfway.
   2. Refuses a commit older than the running one (exit 3) unless `--allow-older`.
   3. Pulls the image before it touches anything. If the pull fails, or the image's baked-in `GIT_SHA` is not the commit, it refuses (exit 3) and production is untouched. Only after that check does it tag a digest pull as `sha-<commit>`.
   4. Pulls every third-party image of the active compose files (every service except `gateway`) before touching anything running, because the stack starts with `--pull never`. If that fails it refuses.
   5. If `app/db/migrations` differs between the running commit and the new one, it takes a database dump first (`scripts/backup.sh --tag pre-deploy`) and refuses if that fails.
   6. When `GRAFANA_ADMIN_PASSWORD` is set, writes `monitoring/metrics_token` and `monitoring/alertmanager/webhook_url` from `.env`, makes sure `monitoring/diablo_token` exists, sets their owner to `65534:65534` (mode 600), and creates `${BACKUP_DIR}/metrics`. Then replaces the containers with `docker compose up -d --no-build --pull never --remove-orphans`, and recreates Caddy when the `Caddyfile` in the tree differs from the one the running container sees (comparing their SHA-256 hashes, because a checkout replaces the file and the container would keep reading the old one).
   7. Waits up to 120 s (`WAIT_SECONDS`) for the gateway's health check; a container that is exited or restarting fails at once. Then a smoke test from inside the container: `/health`, `/ready`, `/v1/status`, the startup log line `admin API on` with `trust_x_forwarded_for` true, and the `version` in `/v1/status` must equal the commit's first 7 characters.
   8. If any of that fails it rolls back to what was running (the `current` line of its state file before this deploy), runs the smoke test again without the version check, and exits 1. If the rollback fails too, or nothing was running before, it exits 2.
   9. On success it writes `/srv/deploy/gateway.state` (`current` and `previous`), adds a line to `/srv/deploy/deploys.log`, restarts Prometheus so it re-reads the token files (monitoring on), tags the running image `gateway:current`, and keeps the newest three images of the repository plus the ones a rollback would use.
9. **Public check.** Back in the workflow, a loop of about 2 minutes asks the public URL for `/health` (200), `/ready` (200), `/metrics` (404) and `/v1/status` (version equals the first 7 characters of the commit; after a manual rollback only the health checks apply). This goes through Caddy and TLS, which the smoke test does not.
10. **If the public check fails**, a `Roll back` step runs `rollback` over ssh, then a `Health after the rollback` step checks `/health` and `/ready` on the public URL. The run is red either way. **If the rollback itself fails**, the run is red and I fix it by hand (see below).

Exit codes of `deploy.sh`: 0 deployed, 1 failed and rolled back, 2 failed and the rollback failed too, 3 refused with nothing touched. `vm-deploy` itself exits 2 for a command it does not allow and 3 when a precondition fails (commit not on `origin/main`, dirty tree).

### What happens when something fails

| Where | What happens | Result |
|---|---|---|
| A CI job fails (tests, checks, scans) | The `image` job does not run | Nothing is pushed, nothing is deployed |
| The image build or the Trivy scan of the image fails | Same | Nothing is pushed |
| `DEPLOY_ENABLED` is not `true` | The deploy job is skipped | The image is in ghcr.io, production is untouched |
| The pull fails, the image is not this commit, or the commit is older than the running one | `deploy.sh` exits 3 | Production is untouched, run is red |
| The new containers do not become healthy, or the smoke test fails | `deploy.sh` rolls back to the previous image, exits 1 | Old version is serving again, run is red |
| The public check fails | The workflow's `Roll back` step runs `rollback` over ssh | Run is red |
| A rollback fails | `deploy.sh` exits 2, or the workflow step fails | Run is red, I fix it by hand (below) |

Two steps after a good deploy only warn and do not undo it: restarting Prometheus and tidying old images. `deploy.sh` prints `WARN` and still exits 0.

## Credentials

- **GitHub, `production` environment:** secrets `DEPLOY_HOST`, `DEPLOY_USER`, `DEPLOY_SSH_KEY` (the private half of a deploy key made for this repo only) and `DEPLOY_KNOWN_HOSTS` (the VM's host key line from `ssh-keyscan -t ed25519 <host>`; I compare its fingerprint with the Oracle console before saving), and the variable `PUBLIC_URL` (`https://gateway-raghav.duckdns.org`, no trailing slash). The environment's branch policy is `main` only. The repository variable `DEPLOY_ENABLED` (a repository variable, not an environment one) turns the deploy job on.
- **On the VM, `~/.ssh/authorized_keys`:** the public half of that key, pinned to a forced command: `restrict,command="/usr/local/bin/vm-deploy gateway" ssh-ed25519 ... gh-deploy-gateway`. `restrict` turns off port forwarding, a terminal and agent forwarding. Diablo has its own key and its own line (`vm-deploy diablo`). The app comes from that line, not from what the client sends, so one key cannot deploy the other app.
- **`/usr/local/bin/vm-deploy`** is a root-owned copy of `ops/vm-deploy`, so a deploy key cannot change what it runs. I install it again whenever `ops/vm-deploy` changes: `sudo install -m 0755 -o root -g root /srv/gateway/ops/vm-deploy /usr/local/bin/vm-deploy`.
- **On the VM, `/srv/gateway/.env`, mode 600:** every application secret. `deploy.sh` stops if the mode is not 600 and never prints a value. It is not in git. The GHCR image holds no secret.
- **No secret in the repo.** `.env.example` has empty values only, `monitoring/metrics_token`, `monitoring/diablo_token` and `monitoring/alertmanager/webhook_url` are in `.gitignore`, and Trivy scans the repository for secrets on every push.
- **Workflow token:** every workflow sets `permissions` to the minimum, and every action is pinned to a commit.

## Settings

Everything the VM needs is in `/srv/gateway/.env`. Copy `.env.example`, fill it in, `chmod 600 .env`. `docker-compose.prod.yml` refuses to start without `POSTGRES_PASSWORD`, `REDIS_PASSWORD` and `SITE_ADDRESS`.

| Name | What it is | How to get it |
|---|---|---|
| `SITE_ADDRESS` | The host name Caddy serves. Required by the prod file | `gateway-raghav.duckdns.org` |
| `ADMIN_KEY` | The dashboard's one login. At least 32 characters, or the admin API stays off (503 `admin_disabled`) | `python3 -c "import secrets; print(secrets.token_urlsafe(32))"` |
| `METRICS_TOKEN` | Bearer token for `/metrics`. When empty, `/metrics` is open and the gateway logs a warning. `deploy.sh` writes it to `monitoring/metrics_token` for Prometheus | same command |
| `POSTGRES_PASSWORD`, `REDIS_PASSWORD` | Letters and digits only, because they go into connection URLs. Postgres reads its password only when the data volume is first created | `openssl rand -hex 24` |
| `KEY_CACHE_SECRET` | Signs the names of cached key records in Redis. Empty means a random one per process, fine for one process. Set it when several gateway processes share one Redis | same command |
| `HF_TOKEN` | Switches the `hf` provider on. Without it `hf` is unconfigured and skipped | huggingface.co settings |
| `DEMO_KEY`, `DEMO_BASE_URL` | `DEMO_KEY` is a gateway key of its own (I named it `demo`), found by its hash. Its presence mounts the simulated provider at `/sim`, and `POST /public/demo` uses it to send 45 test requests to `DEMO_BASE_URL` (default `http://127.0.0.1:8100`, the gateway itself). The requests go to the `demo-*` aliases and a simulated provider answers, so they cost no real tokens, but the key still needs enough `rpm_limit`, `tpm_limit` and `daily_tokens` for them. Empty `DEMO_KEY` switches the demo off | `POST /admin/keys`, then copy the `gw_` key |
| `GRAFANA_ADMIN_PASSWORD` | Setting it turns the monitoring files on in `deploy.sh`. Grafana reads it only on its first start | same command |
| `ALERT_WEBHOOK_URL` | Optional webhook URL for Alertmanager; `deploy.sh` writes it to `monitoring/alertmanager/webhook_url`. Unused while the root receiver in `monitoring/alertmanager/alertmanager.yml` is `none` | webhook provider |
| `COMPOSE_FILE` | On the VM: `docker-compose.yml:docker-compose.prod.yml:docker-compose.monitoring.yml:docker-compose.monitoring.prod.yml:docker-compose.monitoring.diablo.yml` (the last one only with Diablo on the VM). With it a plain `docker compose` in `/srv/gateway` means the production files and can never start the dev stack by mistake. The line is in `.env.example`, commented out | copy it from `.env.example` |
| `GATEWAY_IMAGE` | Which image the gateway service runs. `deploy.sh` sets it for every deploy (a ghcr.io digest reference), so leave it unset. Unset, it is `gateway:current`, the image of the last good deploy | |
| `GIT_SHA` | The version `/v1/status` and `gateway_build_info` report: the commit's first 7 characters. It is baked into the image at build time (`ARG GIT_SHA` in the `Dockerfile`, filled by the CI `image` job from the first 7 characters of the commit) and is `dev` for a local build. It is not set in `.env` | |
| `TRUST_X_FORWARDED_FOR` | Forced to `true` by the prod file, because Caddy is always in front there. See "Dashboard login on a public host" | |
| `PROVIDERS_FILE` | `providers.prod.yaml` in the prod file. To demo failover on the VM, set it to `providers.yaml` and start the mocks with `--profile mocks`; set it back afterwards | |
| `EDGE_NETWORK`, `MONITOR_NETWORK`, `CADDY_SITES_DIR`, `CADDY_HTTP_PORT`, `CADDY_HTTPS_PORT`, `DIABLO_DIR` | Only to move things (defaults: `edge`, `monitor`, `./caddy-sites`, 80, 443, `/srv/diablo`) | |
| `PROMETHEUS_PORT`, `GRAFANA_PORT`, `ALERTMANAGER_PORT` | Host ports on 127.0.0.1 (defaults 9090, 3001 and 9093) | |

All the settings the app itself reads are in `app/config.py`; `.env.example` lists them with their defaults.

### Dashboard login on a public host

The dashboard has one login, the `ADMIN_KEY`. It travels in a header on every admin call, so it must only be served over HTTPS: Caddy gets the certificate on its own, and port 8100 is never published. `TRUST_X_FORWARDED_FOR` is `true` in `docker-compose.prod.yml` and wins over `.env`, because failed logins are limited per client address and behind Caddy every request comes from Caddy's address: with it off, all visitors share one bucket and anyone can lock the dashboard. It has to stay `false` when nothing sits in front (the local file alone), otherwise any caller could send a new address with every guess. Caddy replaces the header with the address it saw, and the gateway reads only the last entry. `deploy.sh` checks the startup log for `admin API on` with `trust_x_forwarded_for` true and fails the deploy otherwise. After 10 wrong keys from one address, every admin call from it gets 429 until attempts refill (one per minute); how to clear that is in [OPERATIONS.md](OPERATIONS.md#when-something-is-wrong).

## Set up the VM from nothing

1. Create the VM (Ubuntu 24.04, arm64), allow ingress on 80 and 443 in the subnet's security list and 22 from my IP, and point both DuckDNS names at its address. The names must resolve before the first start, or Caddy cannot get a certificate. I did this by hand in the Oracle console; there is no Terraform.
2. Copy `scripts/vm-setup.sh` over and run it as the normal user: `REPO_URL=https://github.com/Raghavendra1729-cell/llm-gateway.git bash vm-setup.sh`. It installs Docker Engine and the Compose plugin from Docker's apt repository, adds the user to the `docker` group, opens 80 and 443 in the iptables rules the Oracle image ships with, creates a 2 GB swap file, creates the Docker networks `edge` and `monitor`, creates `/srv/deploy` and `/srv/backups`, and clones the repo into `/srv/gateway`. Running it twice does nothing the second time. Log out and in again afterwards so the docker group applies.
3. Create `/srv/gateway/.env` from `.env.example`, add the `COMPOSE_FILE` line, `chmod 600 .env`.
4. Install the dispatcher: `sudo install -m 0755 -o root -g root /srv/gateway/ops/vm-deploy /usr/local/bin/vm-deploy`.
5. Make one key pair per repo (`ssh-keygen -t ed25519 -f gateway-deploy -C gh-deploy-gateway`), put the public half in `~/.ssh/authorized_keys` with the forced command shown under "Credentials", and the private half into the `production` environment as `DEPLOY_SSH_KEY`. Diablo's key goes in the same way with `vm-deploy diablo`.
6. First deploy by hand, with an image CI has pushed (its digest is in the `image` job's summary): `cd /srv/gateway && scripts/deploy.sh <full commit sha> --image ghcr.io/raghavendra1729-cell/llm-gateway@sha256:<digest>`. The package is public, so no login to ghcr.io is needed.
7. Create the `production` environment in the GitHub repo with the secrets and variable under "Credentials", and set the repository variable `DEPLOY_ENABLED` to `true`.
8. Install the cron lines for backups: `crontab ops/crontab.example` (merge by hand if there are other lines). See [OPERATIONS.md](OPERATIONS.md#backups-and-restore).
9. Check: `https://<host>/health`, `/ready` and `/v1/status` answer, `/metrics` gives 404.

To check the Compose files without starting anything: `docker compose -f docker-compose.yml -f docker-compose.prod.yml config -q` (it fails when a password or `SITE_ADDRESS` is missing from `.env`).

## Deploy and roll back by hand

From my Mac, with the deploy key (the forced command lets this key do only these three things):

```
ssh -i <path to the gateway deploy key> <deploy user>@gateway-raghav.duckdns.org status
ssh -i <path to the gateway deploy key> <deploy user>@gateway-raghav.duckdns.org rollback
ssh -i <path to the gateway deploy key> <deploy user>@gateway-raghav.duckdns.org "deploy <full sha> ghcr.io/raghavendra1729-cell/llm-gateway@sha256:<digest>"
```

`status` prints the state file and the running containers of the project. `rollback` goes back to the `previous` line of `/srv/deploy/gateway.state`, with `--allow-older`, using the `deploy.sh` that is on the host.

From the Actions tab: run **deploy** with `workflow_dispatch` from `main`, `action` = `deploy` or `rollback`. For a deploy, an empty `sha` means the head of `main` and an empty `image` means the `sha-<commit>` tag on ghcr.io.

On the VM, with my own login, `deploy.sh` can be run directly. This is also how to roll back when I know the target:

```
cd /srv/gateway
cat /srv/deploy/gateway.state         # current= and previous=, each "<sha> <image>"
scripts/deploy.sh <full sha> --image ghcr.io/raghavendra1729-cell/llm-gateway:sha-<full sha>
scripts/deploy.sh <older full sha> --image <its image> --allow-older
```

`--allow-older` is what makes a rollback allowed. `--check-proxy` also asks Caddy on the VM for `/health` (200) and `/metrics` (404); it needs `SITE_ADDRESS` to be a real host name. The history of every deploy, refusal and rollback is in `/srv/deploy/deploys.log` (tab separated: UTC time, app, commit, image, result, seconds, commit time; results are `ok`, `rolled-back`, `rollback-failed`, `refused`), and the output of the last ssh-started run is in `/srv/deploy/gateway.last.log`.

If a rollback fails (exit 2), the gateway may be down. Read `docker compose logs gateway` and the last log, look for a good image with `docker images ghcr.io/raghavendra1729-cell/llm-gateway`, and start it with `deploy.sh <its sha> --image <ref> --allow-older`. The newest three images are kept on the VM for this. Rolling back needs the previous image to be on the host or still pullable from ghcr.io.

## Migrations

The schema is numbered SQL files in `app/db/migrations`, applied when the gateway starts and recorded in `schema_migrations`. A rollback changes the code, not the data, and does not undo a migration. So `deploy.sh` takes a dump before a deploy that changes that folder, and to go back further than that I restore the dump by hand ([OPERATIONS.md](OPERATIONS.md#backups-and-restore)). I write a migration so that the previous version still works on the new schema (add first, remove later), because a rolled-back container runs against the database the new one already changed.

## What I ran

All on 2026-12-16, on the VM described above.

- The first run of the pipeline on GitHub was green end to end for this repo and Diablo: arm64 build, Trivy on the built image, push to ghcr.io. The packages are public.
- The first pipeline deploy of the gateway took 24 s. About 6 s of that were failed health checks at 2 s intervals while Caddy, Postgres and Redis were recreated, because their image tags were pinned that day. Diablo took 41 s; building on the VM, the way I did it before, took about 5 minutes. Later forward deploys took 6 to 20 s.
- A manual `workflow_dispatch` deploy of this repo ran green end to end: settings check, ssh, verify. The rollback steps were skipped.
- The forced-command key: from my Mac, `status` worked; `id` and `ls /; id` were refused; an ssh port forward was refused ("administratively prohibited"); the Diablo key asking for the gateway image was refused; bad input exited 2.
- A Diablo deploy printed "waiting for the deploy lock" and went on; that is the host-wide lock being taken before every deploy.
- A commit older than the running one was refused with exit 3, for both apps.
- Rollback to the old images built on the VM (`gateway-local:<sha>`, `diablo-app:<sha>`) worked for both apps and the site stayed healthy. Going forward again worked.
- **Failure drill, push to deploy.** In the evening I pushed a commit that passes CI but cannot start in production: the prod providers file pointed at a file that does not exist. CI went green (tests, checks, image built and pushed) and the deploy job ran. `deploy.sh` on the VM saw "gateway container is restarting", logged "deploy of 6aaf948 failed", rolled back to the previous image (`sha-42a75be`) and printed "rolled back ... it answers". `deploys.log` shows `rolled-back` after 21 s, the deploy job ended red, and the public site was back on the old version. The workflow's own `Roll back` step was skipped: it only runs when the public Verify step fails, and here the script on the VM had already rolled back before Verify.
- I then reverted that commit with a normal push to `main`. CI went green, the image was built and pushed, and the deploy job ran by itself and succeeded: `deploys.log` shows `ok` in 14 s and `/v1/status` showed the new version. From `git push` to live took about 4 minutes, with no manual step.
- Through the live site, a question to Diablo's chat returned an answer with sources. The gateway log shows alias `main` to provider `hf`, no failovers, and the same request id in both services.
- After all of this the VM used 1.3 GB of 11.9 GB RAM, no swap, 12 of 48 GB disk, load about 0.3, no restarts and no OOM kills. All containers are `restart: unless-stopped`.

What the real run found that my tests with a fake `docker` did not: the dispatcher checked out the old commit before a rollback, so the old `deploy.sh` ran and did not know `--image`. Now a rollback, or a refused older commit, runs the `deploy.sh` that is on the host. Reviewing the scripts also found and fixed: `RepoDigests[0]` on a runner can be the local name (now the ghcr entry is picked); a rollback to an old image failed the version check (the version is only checked for new images); an ssh disconnect could kill a deploy halfway (HUP is ignored and output goes through `tee`); and the local `sha-` tag was applied before the `GIT_SHA` check (moved after it).

## What this is not

- **Not zero downtime.** One VM and one gateway container. Every deploy restarts the gateway container, and requests fail for those seconds.
- **No blue/green, no canary, no staging environment.** The new version takes all traffic as soon as it is up.
- **Not a pull request flow.** I push straight to `main` on a solo repo. Pull requests and branch protection are not enforced. CI still gates the image and the deploy.
- **Rollback is for code.** The Postgres volume is not rolled back.
- **The images are public.** There is no secret in them, but anyone can pull them.
- **No alert notifications outside the VM.** Alertmanager runs with receiver `none`, so alerts stay on the VM. A failing deploy shows as a red run (GitHub emails me), not as a page.
- **Not tested here:** the Oracle idle-reclaim question above, a certificate renewal, a deploy that changes a migration (the pre-deploy dump), and a failed public check that triggers the workflow's `Roll back` step. Nothing in the repo tests `deploy.sh` or `vm-deploy` with an automated test.

## What I would change with more than one machine

- Keep building once and promote the same digest through the stages. That part is already the design; with more machines, every one pulls that digest, and a rollback is deploying the previous digest.
- Put the machines behind a load balancer and bring the new version up next to the old one: blue/green (switch all traffic after the new set passes its checks, keep the old set for a quick switch back) or canary (send a small share, compare the error rate and latency from `/metrics`, then widen).
- Write every migration so that the old code works on the new schema, and remove columns only one release later, because during a rollout both versions run against one database.
- Add a staging environment that gets every commit first, with the same compose files and the same smoke test.
- Health and breaker state live in each gateway process, so several copies would each keep their own; that would need thought before running more than one.
- Switch Alertmanager's receiver from `none` to a webhook or paging service instead of checking the Alertmanager and Prometheus pages by hand.
