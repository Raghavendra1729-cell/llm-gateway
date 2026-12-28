# Deployment

How a commit of this repo gets onto the server, how it comes back off, and how to set the server up again from zero. Why I chose this way is in [DECISIONS.md](DECISIONS.md#deployment).

This repo owns the shared half of the server: Caddy, the monitoring stack, `scripts/vm-setup.sh`, and `ops/vm-deploy`, the command that both apps' deploy keys run. Diablo's side is in [its own DEPLOYMENT.md](https://github.com/Raghavendra1729-cell/Diablo/blob/main/docs/DEPLOYMENT.md).

Links: [live site](https://gateway-raghav.duckdns.org), [running version](https://gateway-raghav.duckdns.org/v1/status), [CI and deploy runs](https://github.com/Raghavendra1729-cell/llm-gateway/actions), [container image](https://github.com/Raghavendra1729-cell/llm-gateway/pkgs/container/llm-gateway).

## The server

| Thing | Value |
|---|---|
| Machine | One Oracle Cloud VM in the Hyderabad region: VM.Standard.A1.Flex, Ubuntu 24.04 on arm64 |
| Size | 2 OCPU, 12 GB, 50 GB disk, a 2 GB swap file |
| Cost | Free, inside Oracle's free ARM allowance |
| Host names | https://gateway-raghav.duckdns.org and https://diablo-raghav.duckdns.org, from DuckDNS |
| TLS | One Caddy serves both names with Let's Encrypt certificates and renews them about 30 days before they expire. HTTP redirects to HTTPS |
| Open ports | 22, 80 and 443. `/metrics` answers 404 on both public names |
| Folders | `/srv/gateway` (this repo), `/srv/diablo`, `/srv/deploy` (state files, lock, `deploys.log`), `/srv/backups` (database dumps) |
| Compose project | `gateway`: gateway, Postgres, Redis, Caddy, Prometheus, Grafana, Loki, Alloy, Alertmanager and five exporters. Third-party versions are pinned in the Compose files |
| Networks | `edge` (Caddy and Diablo), `monitor` (Prometheus and Diablo), and each project's own default network. The gateway is only on its default one |
| Image | `ghcr.io/raghavendra1729-cell/llm-gateway`, tags `sha-<commit>` and `main`, public |

Oracle's free ARM allowance is 2 OCPU and 12 GB (1,500 OCPU hours and 9,000 GB hours a month), and this machine uses all of it. The account is on Pay As You Go to avoid "out of capacity" errors, with a quota policy and a budget alert.

The picture is in [ARCHITECTURE.md](ARCHITECTURE.md#where-it-runs), memory limits, backups and logs are in [OPERATIONS.md](OPERATIONS.md), monitoring is in [OBSERVABILITY.md](OBSERVABILITY.md).

Compared with the local file, `docker-compose.prod.yml`:

- refuses to start until `.env` has `POSTGRES_PASSWORD`, `REDIS_PASSWORD` and `SITE_ADDRESS`;
- publishes no host port except Caddy's 80 and 443;
- leaves the mocks out (they start only with `--profile mocks`) and uses `providers.prod.yaml`;
- runs the gateway with no Linux capabilities, sets memory limits and rotates the container logs.

Caddy also reads extra site files from `caddy-sites/*.caddy`, which is how Diablo gets its host name.

## From push to live

```mermaid
flowchart TD
    A["git push to main"] --> B["CI: tests, UI,<br/>config checks,<br/>repo scan"]
    B -->|"anything fails"| X1["Nothing is pushed<br/>or deployed"]
    B --> C["Image job, arm64:<br/>build once, import<br/>the app, scan<br/>that image"]
    C -->|"build error or finding"| X1
    C --> D["Push to ghcr.io,<br/>hand on the digest"]
    D --> G["deploy.yml by ssh:<br/>vm-deploy, then<br/>scripts/deploy.sh"]
    G -->|"pull or dump fails,<br/>wrong or older commit"| X3["Refused, running<br/>version untouched"]
    G --> H["Replace the<br/>containers, wait<br/>for health, check<br/>the version"]
    H -->|"fails"| R1["deploy.sh puts the<br/>old version back,<br/>the run is red"]
    H --> I["The workflow asks<br/>the public URL for<br/>up to 2 minutes"]
    I -->|"fails"| R2["The workflow rolls<br/>back over ssh,<br/>the run is red"]
    I --> J["Live"]
```

1. **Checks**, in parallel (`.github/workflows/ci.yml`, also on pull requests).
   - `test`: ruff and pytest with a real Postgres and Redis.
   - `ui`: lint, type check, unit tests and build of `admin-ui`.
   - `checks`: shellcheck, actionlint, the tests of the deploy and backup-copy scripts, `docker compose config`, `promtool` (config, rules, rule unit tests), `amtool`, the Loki and Alloy configs, the dashboard files, `caddy validate`.
   - `trivy-repo`: dependencies, secrets and the Dockerfile.
2. **One image.** The `image` job needs all four. It builds on a native arm64 runner, because the server is arm64, imports the app inside the image, and scans that exact image for fixable high and critical findings. On a push to `main` it pushes the image and passes on its digest.
3. **Deploy job.** Only for a push to `main`, and only when the repository variable `DEPLOY_ENABLED` is `true`. It runs in the `production` environment, one deploy at a time, and connects with a pinned host key.
4. **`vm-deploy`** is all the deploy key can run. It accepts `deploy <sha> <image>`, `rollback` and `status`, insists on this repo's image, requires the commit to be on `origin/main` and a clean working tree, checks the commit out and starts `scripts/deploy.sh`.
5. **`deploy.sh`**, in order:
   1. Takes the host-wide lock, so a gateway deploy and a Diablo deploy never overlap. A dropped ssh connection cannot stop it halfway.
   2. Refuses a commit older than the running one, unless `--allow-older`.
   3. Pulls the image and the third-party images before it touches anything. It refuses when a pull fails or when the image was not built from this commit.
   4. Takes a database dump first when `app/db/migrations` changed, and refuses if that fails.
   5. Writes the token files for the monitoring, replaces Caddy if the `Caddyfile` changed, and then replaces the containers.
   6. Waits up to 120 s for the health check. Then it asks `/health`, `/ready` and `/v1/status` from inside the container, checks that `TRUST_X_FORWARDED_FOR` is on, and compares the version with the commit.
   7. If any of that fails, it puts back what was running before.
   8. If all is well, it restarts the monitoring containers that read their config only at the start (Prometheus, Grafana, Loki, Alloy, Alertmanager and the blackbox exporter), shares the public Grafana dashboard, writes `/srv/deploy/gateway.state` and a line in `deploys.log`, and keeps the newest three images plus the ones a rollback needs. A problem with the monitoring or the old images only prints a warning.
6. **Public check.** The workflow asks the public URL for `/health` (200), `/ready` (200), `/metrics` (404) and `/v1/status` (this commit) for up to 2 minutes. This goes through Caddy and TLS. If it fails, the workflow runs `rollback` over ssh and checks the health again.

### How a bad release goes back

There are two ways back, and the state file is the difference. Here version A is running and B is the new one.

```mermaid
sequenceDiagram
    participant W as deploy.yml
    participant V as vm-deploy
    participant D as deploy.sh
    participant S as gateway.state
    participant G as Gateway container
    W->>V: ssh, deploy B
    V->>D: run deploy.sh for B
    D->>S: read current, it is A
    D->>G: replace A with B
    D->>G: check health and version
    alt a check on the server fails
        D->>G: put A back and check it
        D-->>W: exit 1, the state still says A
    else all pass
        D->>S: current = B, previous = A
        D-->>W: exit 0
        W->>G: check the public URL
        opt the public check fails
            W->>V: ssh, rollback
            V->>S: read previous, it is A
            V->>D: run deploy.sh for A
            D->>G: replace B with A and check it
            D->>S: current = A, previous = B
        end
    end
```

`deploy.sh` writes the state file only after its own checks pass. So it can go back to `current` by itself, and only a failure seen from outside needs `previous`.

### Exit codes

| Exit code of `deploy.sh` | Meaning |
|---|---|
| 0 | deployed |
| 1 | failed, and the old version is back |
| 2 | failed, and the rollback failed too: see [below](#when-a-rollback-fails) |
| 3 | refused, nothing was touched |

`vm-deploy` itself exits 2 for a command it does not allow and 3 when a precondition fails.

### What a visitor notices

While a deploy replaces the container, nothing answers on its port. Caddy keeps the requests that come in that time and tries again until the new version answers, for up to 15 seconds. So a visitor waits a moment and does not see an error.

I measured it on 29 December 2026 on my laptop, in a copy of the server: the same images, Caddy files and deploy script, and about 10 requests a second (the page, `/health`, a small POST) for 20 to 50 seconds around each deploy.

| Three deploys each | Failed before | Failed now | Longest wait now |
|---|---|---|---|
| Nobody is getting an answer | 92 of 698 | 0 of 646 | 2.6 s |
| A long answer is running | 244 of 880 | 0 of 1,164 | 14.2 s |

On the live site a probe that asked once a second during three deploys had counted 6 failed checks of 235, 4 of 304 and 2 of 259 before the change.

- **An answer that is running** is finished by the old version, for up to 10 seconds. New requests wait in Caddy until then.
- **A POST is sent once.** Caddy tries again only while it cannot connect. Once the app has the request, it is not sent again. I sent 60 questions with their own ids while the container was replaced: 60 answers, and one usage row for each id.
- **A release that cannot start** goes back by itself. I tried one in the same copy of the server: the old version was back after 15 seconds, and 0 of 400 requests failed. The longest waited 8.7 seconds.
- **When the app is really down,** a visitor waits 15 seconds and then gets a 502.
- **When the `Caddyfile` changes,** Caddy is replaced too, and both sites are unreachable for a moment: about 0.3 s when nobody is getting an answer. With an answer running it is about 2 s, and that answer is cut off.

## Credentials

- **GitHub, `production` environment** (only for `main`): secrets `DEPLOY_HOST`, `DEPLOY_USER`, `DEPLOY_SSH_KEY` and `DEPLOY_KNOWN_HOSTS` (the line from `ssh-keyscan -t ed25519 <host>`; compare its fingerprint with the Oracle console before saving), and the variable `PUBLIC_URL` (`https://gateway-raghav.duckdns.org`, no trailing slash). `DEPLOY_ENABLED` is a repository variable.
- **On the server, `~/.ssh/authorized_keys`:** one line per app, so one key cannot deploy the other app: `restrict,command="/usr/local/bin/vm-deploy gateway" ssh-ed25519 ... gh-deploy-gateway`. `restrict` turns off port forwarding, a terminal and agent forwarding.
- **`/usr/local/bin/vm-deploy`** is a root-owned copy of `ops/vm-deploy`, so a deploy key cannot change what it runs. Install it again when `ops/vm-deploy` changes: `sudo install -m 0755 -o root -g root /srv/gateway/ops/vm-deploy /usr/local/bin/vm-deploy`.
- **`/srv/gateway/.env`, mode 600,** has every application secret. `deploy.sh` stops if the mode is not 600 and never prints a value. No secret is in git or in the image: `.env.example` has empty values, the token files are in `.gitignore`, and Trivy scans the repo for secrets on every push.
- **Workflows** have the minimum `permissions`, and every action is pinned to a commit.

## Settings

Everything the server needs is in `/srv/gateway/.env`. `.env.example` lists all settings with their defaults; these matter on a public host.

| Name | What it is | How to get it |
|---|---|---|
| `SITE_ADDRESS` | The host name Caddy serves. Required by the prod file | `gateway-raghav.duckdns.org` |
| `ADMIN_KEY` | The dashboard's one login. Under 32 characters the admin API stays off (503 `admin_disabled`) | `python3 -c "import secrets; print(secrets.token_urlsafe(32))"` |
| `METRICS_TOKEN` | Bearer token for `/metrics`. When empty, `/metrics` is open and the gateway logs a warning | same command |
| `POSTGRES_PASSWORD`, `REDIS_PASSWORD` | Letters and digits only, because they go into connection URLs | `openssl rand -hex 24` |
| `KEY_CACHE_SECRET` | Signs the names of cached key records in Redis. Empty means a random one per process | same command |
| `HF_TOKEN` | Switches the `hf` provider on. Without it `hf` is unconfigured and skipped | huggingface.co settings |
| `DEMO_KEY`, `DEMO_BASE_URL` | Switches the public example on ([below](#the-example-traffic-key)) | `POST /admin/keys`, then copy the `gw_` key |
| `GRAFANA_ADMIN_PASSWORD` | Setting it turns the monitoring files on in `deploy.sh`. Grafana reads it only on its first start | `openssl rand -hex 24` |
| `ALERT_WEBHOOK_URL` | Optional webhook address for alerts, see [OBSERVABILITY.md](OBSERVABILITY.md#alerts) | webhook provider |
| `COMPOSE_FILE` | The Compose files a plain `docker compose` uses ([below](#compose-files-on-the-vm)) | copy it from `.env.example` |
| `GATEWAY_IMAGE` | The image to run. Leave it unset: `deploy.sh` sets it for every deploy | |
| `GIT_SHA` | The running version. Do not set it in `.env`: CI bakes it into the image | |
| `TRUST_X_FORWARDED_FOR` | Forced to `true` by the prod file, because Caddy is always in front there. See [below](#dashboard-login-on-a-public-host) | |
| `PROVIDERS_FILE` | `providers.prod.yaml` in the prod file | |
| `EDGE_NETWORK`, `MONITOR_NETWORK` | Docker network names (defaults `edge`, `monitor`) | |
| `CADDY_SITES_DIR`, `DIABLO_DIR` | Folders (defaults `./caddy-sites`, `/srv/diablo`) | |
| `CADDY_HTTP_PORT`, `CADDY_HTTPS_PORT` | Caddy's host ports (defaults 80 and 443) | |
| `PROMETHEUS_PORT`, `GRAFANA_PORT`, `ALERTMANAGER_PORT` | Host ports on 127.0.0.1 (defaults 9090, 3001 and 9093) | |

Notes on some of them:

- **`METRICS_TOKEN`:** `deploy.sh` writes it to `monitoring/metrics_token` for Prometheus.
- **`POSTGRES_PASSWORD`:** Postgres reads it only when the data volume is first created.
- **`KEY_CACHE_SECRET`:** a random one is fine for one process. Set it when several gateway processes share one Redis.
- **`GATEWAY_IMAGE`:** `deploy.sh` sets a ghcr.io digest reference. Unset, it is `gateway:current`, the image of the last good deploy.
- **`GIT_SHA`:** the commit's first 7 characters, or `dev` for a local build. `/v1/status` and `gateway_build_info` report it.
- **`PROVIDERS_FILE`:** to demo failover on the VM, set it to `providers.yaml` and start the mocks with `--profile mocks`. Set it back afterwards.

### The example traffic key

`DEMO_KEY` is a gateway key of its own (I named it `demo`), found by its hash. When it is set, the simulated provider is mounted at `/sim`, and `POST /public/demo` uses the key to send 45 test requests to `DEMO_BASE_URL` (default `http://127.0.0.1:8100`, the gateway itself). A simulated provider answers, but the key still needs enough `rpm_limit`, `tpm_limit` and `daily_tokens` for them. An empty `DEMO_KEY` switches the demo off.

### Compose files on the VM

On the VM `COMPOSE_FILE` is this line, without a break. The last file is only for a VM with Diablo on it:

```text
docker-compose.yml:docker-compose.prod.yml:docker-compose.monitoring.yml:docker-compose.monitoring.prod.yml:docker-compose.monitoring.diablo.yml
```

With it a plain `docker compose` in `/srv/gateway` means the production files and can never start the dev stack by mistake. The line is in `.env.example`, commented out and without the last file.

### Dashboard login on a public host

The dashboard has one login, the `ADMIN_KEY`. It travels in a header on every admin call, so it must only be served over HTTPS: Caddy gets the certificate on its own, and port 8100 is never published.

Failed logins are limited per client address, and behind Caddy every request comes from Caddy's address. That is what `TRUST_X_FORWARDED_FOR` is for:

- **On behind Caddy.** It is `true` in `docker-compose.prod.yml` and wins over `.env`. With it off, all visitors share one bucket and anyone can lock the dashboard.
- **Off when nothing sits in front** (the local file alone). Otherwise any caller could send a new address with every guess.
- **Only the last entry counts.** Caddy replaces the header with the address it saw, and the gateway reads only the last entry.
- **Checked on every deploy.** `deploy.sh` looks in the startup log for `admin API on` with `trust_x_forwarded_for` true and fails the deploy when it is false.

After 10 wrong keys from one address, every admin call from it gets 429 until attempts refill (one per minute); how to clear that is in [OPERATIONS.md](OPERATIONS.md#when-something-is-wrong).

## A new server from zero

1. Create the VM (Ubuntu 24.04, arm64). In the subnet's security list allow 80 and 443 from everywhere and 22 from my own address. Point both DuckDNS names at it before the first start, or Caddy cannot get a certificate.
2. Copy `scripts/vm-setup.sh` over and run it as the normal user: `REPO_URL=https://github.com/Raghavendra1729-cell/llm-gateway.git bash vm-setup.sh`. It installs Docker, opens 80 and 443 in the iptables rules the Oracle image ships with, makes a 2 GB swap file, the networks `edge` and `monitor` and the folders under `/srv`, and clones the repo into `/srv/gateway`. It is safe to run twice. Log out and in again so the docker group applies.
3. Create `/srv/gateway/.env` from `.env.example`, with the values under [Settings](#settings) and the `COMPOSE_FILE` line, then `chmod 600 .env`. The secrets are not in git, so keep a copy of this file somewhere safe.
4. Install the deploy command: `sudo install -m 0755 -o root -g root /srv/gateway/ops/vm-deploy /usr/local/bin/vm-deploy`.
5. Make one key pair per repo (`ssh-keygen -t ed25519 -f gateway-deploy -C gh-deploy-gateway`). The public half goes into `authorized_keys` as shown under [Credentials](#credentials), the private half into the `production` environment in GitHub, with the other secrets and `PUBLIC_URL`.
6. First deploy by hand, with an image CI has pushed (its digest is in the `image` job's summary): `cd /srv/gateway && scripts/deploy.sh <full commit sha> --image ghcr.io/raghavendra1729-cell/llm-gateway@sha256:<digest>`.
7. If there is a dump, restore it ([OPERATIONS.md](OPERATIONS.md#backups-and-restore)). Without one the database starts empty: make new keys with `scripts/seed_key.py` and give Diablo its new key.
8. Install the backup jobs: `crontab ops/crontab.example` (merge by hand if there are other lines).
9. Check `https://<host>/health`, `/ready` and `/v1/status`, and that `/metrics` gives 404. Then set `DEPLOY_ENABLED` to `true`.
10. Diablo comes second, with its own `scripts/vm-setup.sh`, because this repo owns Caddy and the shared networks.

To check the Compose files without starting anything: `docker compose -f docker-compose.yml -f docker-compose.prod.yml config -q`.

## Deploy and roll back by hand

From my Mac, with the deploy key:

```bash
ssh -i <path to the gateway deploy key> <deploy user>@gateway-raghav.duckdns.org status
ssh -i <path to the gateway deploy key> <deploy user>@gateway-raghav.duckdns.org rollback
ssh -i <path to the gateway deploy key> <deploy user>@gateway-raghav.duckdns.org "deploy <full sha> ghcr.io/raghavendra1729-cell/llm-gateway@sha256:<digest>"
```

`status` prints the state file and the running containers of the project. `rollback` goes back to the `previous` line of `/srv/deploy/gateway.state`, with `--allow-older`, using the `deploy.sh` that is on the host.

From the Actions tab: run **deploy** with `workflow_dispatch` from `main`, `action` = `deploy` or `rollback`. For a deploy, an empty `sha` means the head of `main` and an empty `image` means the `sha-<commit>` tag on ghcr.io.

On the VM, with my own login, `deploy.sh` can be run directly. This is also how to roll back when I know the target:

```bash
cd /srv/gateway
cat /srv/deploy/gateway.state         # current= and previous=, each "<sha> <image>"
scripts/deploy.sh <full sha> --image ghcr.io/raghavendra1729-cell/llm-gateway:sha-<full sha>
scripts/deploy.sh <older full sha> --image <its image> --allow-older
```

`--allow-older` is what makes a rollback allowed. `--check-proxy` also asks Caddy on the VM for `/health` (200) and `/metrics` (404); it needs `SITE_ADDRESS` to be a real host name. The history of every deploy, refusal and rollback is in `/srv/deploy/deploys.log` (tab separated: UTC time, app, commit, image, result, seconds, commit time; results are `ok`, `rolled-back`, `rollback-failed`, `refused`), and the output of the last ssh-started run is in `/srv/deploy/gateway.last.log`.

### When a rollback fails

Exit code 2 means the gateway may be down. Read `docker compose logs gateway` and the last log, look for a good image with `docker images ghcr.io/raghavendra1729-cell/llm-gateway`, and start it with `deploy.sh <its sha> --image <ref> --allow-older`. The newest three images are kept on the VM for this. Rolling back needs the previous image to be on the host or still pullable from ghcr.io.

## Migrations

The schema is numbered SQL files in `app/db/migrations`, applied when the gateway starts and recorded in `schema_migrations`. A rollback changes the code, not the data, and does not undo a migration. So `deploy.sh` takes a dump before a deploy that changes that folder, and to go back further than that I restore the dump by hand ([OPERATIONS.md](OPERATIONS.md#backups-and-restore)). I write a migration so that the previous version still works on the new schema (add first, remove later), because a rolled-back container runs against the database the new one already changed.

## What I ran

On the server:

- **A release that cannot start** (2026-12-16). I pushed a commit that passes CI but points at a providers file that does not exist. The deploy job ran, `deploy.sh` saw the container restarting and put the previous image back after 21 s, the run was red, and the public site was on the old version. I reverted the commit with a normal push, and it was live about 4 minutes after `git push` with no manual step.
- **Speed.** The first pull-by-digest deploy took 24 s, later ones 6 to 20 s, and the one that added the monitoring stack 36 s. Building Diablo on the server, as I did before, took about 5 minutes.
- **The deploy key.** From my Mac, `status` worked. `id`, `ls /; id` and an ssh port forward were refused, and so was the Diablo key asking for the gateway image.
- **Refusals and the lock.** A commit older than the running one was refused for both apps, and a Diablo deploy waited for the lock and then went on.
- **Rollback to older images** worked for both apps, and so did going forward again.
- **A reboot for a new kernel** (December 2026), after I had taken fresh backups and tested them by restoring them. Both sites were ready again within 54 s and all 15 containers came back by themselves.
- **One question through both apps.** Diablo's answer came back with sources, and both logs had the same request id.

The first real run also found a bug that my tests with a fake `docker` had passed: before a rollback the dispatcher checked out the old commit, so that commit's older `deploy.sh` ran and did not know `--image`. Now a rollback runs the `deploy.sh` that is on the host.
