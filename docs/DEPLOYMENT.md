# Deployment

How a commit of this repo gets onto the server, how it comes back off, and how to set the server up again from zero. Why I chose this way is in [DECISIONS.md](DECISIONS.md#deployment).

This repo also owns what both apps share on the server: Caddy, the monitoring stack and `vm-deploy`, the one command their deploy keys can run. Diablo's side is in [its own DEPLOYMENT.md](https://github.com/Raghavendra1729-cell/Diablo/blob/main/docs/DEPLOYMENT.md).

Links: [live site](https://gateway-raghav.duckdns.org), [running version](https://gateway-raghav.duckdns.org/v1/status), [CI and deploy runs](https://github.com/Raghavendra1729-cell/llm-gateway/actions), [container image](https://github.com/Raghavendra1729-cell/llm-gateway/pkgs/container/llm-gateway).

## The server

| Thing | Value |
|---|---|
| Machine | One Oracle Cloud VM in the Hyderabad region: VM.Standard.A1.Flex, Ubuntu 24.04 on arm64 |
| Size | 2 OCPU, 12 GB, 50 GB disk, a 2 GB swap file |
| Cost | Free. It uses all of Oracle's free ARM allowance (1,500 OCPU hours and 9,000 GB hours a month) |
| Host names | https://gateway-raghav.duckdns.org and https://diablo-raghav.duckdns.org, from DuckDNS, with Let's Encrypt certificates |
| Folders | `/srv/gateway` (this repo), `/srv/diablo`, `/srv/deploy` (state files, lock, `deploys.log`), `/srv/backups` (database dumps) |
| Compose project | `gateway`: gateway, Postgres, Redis, Caddy, Prometheus, Grafana, Loki, Alloy, Alertmanager and five exporters |
| Image | `ghcr.io/raghavendra1729-cell/llm-gateway`, tags `sha-<commit>` and `main`, public |

The picture with the networks and ports is in [ARCHITECTURE.md](ARCHITECTURE.md#where-it-runs).

`docker-compose.prod.yml` is what differs from my laptop. It refuses to start without the passwords and `SITE_ADDRESS`, and publishes only Caddy's ports 80 and 443. It leaves the mocks out, uses `providers.prod.yaml`, and sets memory limits and log rotation. The gateway runs without Linux capabilities.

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

1. **Checks.** Four jobs in parallel (`.github/workflows/ci.yml`, also on pull requests): the tests with a real Postgres and Redis, the UI, the config files with the shell scripts and the tests of the deploy scripts, and a scan of the repo for known holes and secrets.
2. **One image.** When all four are green, CI builds the image on an arm64 runner, because the server is arm64. It imports the app inside the image, and scans exactly this image for high and critical findings that have a fix. On a push to `main` it pushes the image and passes on its digest.
3. **The ssh call.** Only for a push to `main`, one deploy at a time, and only when the repository variable `DEPLOY_ENABLED` is `true`. The key can start nothing but `vm-deploy`. That accepts `deploy <sha> <image>`, `rollback` and `status`, and takes only an image of this repo and a commit on `origin/main`.
4. **`deploy.sh` on the server:**
   - It takes a lock, so a gateway deploy and a Diablo deploy never overlap.
   - It pulls all images before it touches anything. It refuses a commit older than the running one, and an image that was not built from this commit.
   - It takes a database dump when `app/db/migrations` changed.
   - It replaces Caddy if the `Caddyfile` changed, and then the containers.
   - It waits up to 120 s for the health check and compares the running version with the commit. Without that a deploy could look green while the old container still answers.
   - If any of that fails, it puts back what was running before.
   - At the end it writes `/srv/deploy/gateway.state`, restarts the monitoring so it reads its config again, and removes old images except the newest three and the ones a rollback needs.
5. **Public check.** The workflow asks the public URL for `/health` (200), `/ready` (200), `/metrics` (404) and `/v1/status` (this commit) for up to 2 minutes.

A dropped ssh connection does not stop a deploy halfway.

### How a bad release goes back

| Who sees the problem | What happens |
|---|---|
| `deploy.sh`, on the server | It starts the image that ran before. The state file still names that one, because it is only written after all checks passed |
| The workflow, from outside | It calls `rollback` over ssh, and `vm-deploy` deploys the `previous` line of the state file |

In both cases the workflow run is red. The exit code of `deploy.sh` says how it ended: 0 deployed, 1 failed and the old version is back, 2 failed and [the rollback failed too](#when-a-rollback-fails), 3 refused with nothing touched.

### What a visitor notices

While a deploy replaces the container, nothing answers on its port. Caddy keeps the requests that come in meanwhile and tries again until the new version answers, for up to 15 seconds. So a visitor waits a moment and sees no error.

I measured it on 29 December 2026 on my laptop, in a copy of the server with the same images, Caddy files and deploy script. About 10 requests a second (the page, `/health`, a small POST) came in for 20 to 50 seconds around each deploy.

| Three deploys each | Failed before | Failed now | Longest wait now |
|---|---|---|---|
| Nobody is getting an answer | 92 of 698 | 0 of 646 | 2.6 s |
| A long answer is running | 244 of 880 | 0 of 1,164 | 14.2 s |
| Together | 336 of 1,578 | 0 of 1,810 | |

On the live site, before the change, a check once a second had failed 6 of 235, 4 of 304 and 2 of 259 times in three deploys.

- **An answer that is running** is finished by the old version, for up to 10 seconds. New requests wait until then. On the server, which starts slower than my laptop, that and the start together can be more than 15 seconds, and then a few requests still fail.
- **A POST is sent once,** because Caddy tries again only while it cannot connect. I sent 60 questions with their own ids during a deploy: 60 answers, and one usage row for each.
- **A release that cannot start.** In the same copy the old version was back after 15 seconds, and 0 of 400 requests failed. The longest waited 8.7 seconds.
- **When the `Caddyfile` changes,** Caddy is replaced too, and both sites are unreachable for about 0.3 s. With an answer running it is about 2 s, and that answer is cut off.

## Credentials

- **GitHub, `production` environment** (only for `main`): secrets `DEPLOY_HOST`, `DEPLOY_USER`, `DEPLOY_SSH_KEY` and `DEPLOY_KNOWN_HOSTS` (the line from `ssh-keyscan -t ed25519 <host>`; compare its fingerprint with the Oracle console before saving), and the variable `PUBLIC_URL` (`https://gateway-raghav.duckdns.org`, no trailing slash).
- **On the server, `~/.ssh/authorized_keys`:** one line per app, so one key cannot deploy the other app: `restrict,command="/usr/local/bin/vm-deploy gateway" ssh-ed25519 ... gh-deploy-gateway`. `restrict` turns off port forwarding and a terminal.
- **`/usr/local/bin/vm-deploy`** is a root-owned copy of `ops/vm-deploy`, so a deploy key cannot change what it runs. When the file in the repo changes, install it again (step 4 [below](#a-new-server-from-zero)).
- **`/srv/gateway/.env`, mode 600,** has every application secret. `deploy.sh` stops if the mode is not 600. No secret is in git or in the image, and Trivy scans the repo for secrets on every push.
- **Workflows** have the minimum `permissions`, and every action is pinned to a commit.

## Settings

Everything the server needs is in `/srv/gateway/.env`. `.env.example` lists all settings with their defaults; these matter on a public host.

| Name | What it is | How to get it |
|---|---|---|
| `SITE_ADDRESS` | The host name Caddy serves. Required by the prod file | `gateway-raghav.duckdns.org` |
| `ADMIN_KEY` | The dashboard's one login. Under 32 characters the admin API stays off | `python3 -c "import secrets; print(secrets.token_urlsafe(32))"` |
| `METRICS_TOKEN` | Bearer token for `/metrics`. When empty, `/metrics` is open and the gateway logs a warning | same command |
| `KEY_CACHE_SECRET` | Makes the names of cached key records in Redis. Empty means a random one per process, which is fine for one process | same command |
| `POSTGRES_PASSWORD`, `REDIS_PASSWORD` | Letters and digits only, because they go into connection URLs. Postgres reads its password only when the data volume is first created | `openssl rand -hex 24` |
| `HF_TOKEN` | Switches the `hf` provider on. Without it `hf` is skipped | huggingface.co settings |
| `DEMO_KEY` | Switches the public example on ([below](#the-example-traffic-key)) | `POST /admin/keys`, then copy the `gw_` key |
| `GRAFANA_ADMIN_PASSWORD` | Setting it turns the monitoring files on in `deploy.sh`. Grafana reads it only on its first start | `openssl rand -hex 24` |
| `ALERT_WEBHOOK_URL` | Optional webhook address for alerts, see [OBSERVABILITY.md](OBSERVABILITY.md#alerts) | webhook provider |
| `COMPOSE_FILE` | The Compose files a plain `docker compose` uses ([below](#compose-files-on-the-vm)) | copy it from `.env.example` |

Not to set there: `GATEWAY_IMAGE` (`deploy.sh` sets it), `GIT_SHA` (it is in the image) and `TRUST_X_FORWARDED_FOR` (the prod file [turns it on](#dashboard-login-on-a-public-host)).

To demo failover on the VM, set `PROVIDERS_FILE` to `providers.yaml` and start the mocks with `--profile mocks`. Set it back afterwards.

### The example traffic key

`DEMO_KEY` is a gateway key of its own, and the buttons on the public page send their requests with it. No real model is called, but the key needs enough `rpm_limit`, `tpm_limit` and `daily_tokens` for 45 requests. Empty switches the example off.

### Compose files on the VM

On the VM `COMPOSE_FILE` is this line, without a break. The last file is only for a VM with Diablo on it:

```text
docker-compose.yml:docker-compose.prod.yml:docker-compose.monitoring.yml:docker-compose.monitoring.prod.yml:docker-compose.monitoring.diablo.yml
```

So a plain `docker compose` in `/srv/gateway` never starts the dev stack by mistake.

### Dashboard login on a public host

The `ADMIN_KEY` travels in a header on every admin call, so the dashboard must only be served over HTTPS. Caddy gets the certificate on its own, and port 8100 is never published.

Failed logins are limited per client address. Behind Caddy every request comes from Caddy's address, so `TRUST_X_FORWARDED_FOR` tells the gateway to read the real one from the header that Caddy sets.

- **On behind Caddy.** Otherwise all visitors share one count, and anyone can lock the dashboard. `deploy.sh` fails the deploy when it is off.
- **Off when nothing sits in front,** as on a laptop. Otherwise any caller could send a new address with every guess.

How to clear the count of an address is in [OPERATIONS.md](OPERATIONS.md#too-many-admin-logins).

## A new server from zero

1. Create the VM (Ubuntu 24.04, arm64). In the subnet's security list allow 80 and 443 from everywhere and 22 from my own address. Point both DuckDNS names at it, or Caddy cannot get a certificate.
2. Copy `scripts/vm-setup.sh` over and run it as the normal user: `REPO_URL=https://github.com/Raghavendra1729-cell/llm-gateway.git bash vm-setup.sh`. It installs Docker, opens 80 and 443 in the iptables rules of the Oracle image, makes the swap file, the networks `edge` and `monitor` and the folders under `/srv`, and clones the repo. It is safe to run twice. Log out and in again so the docker group applies.
3. Create `/srv/gateway/.env` from `.env.example`, with the values under [Settings](#settings) and the `COMPOSE_FILE` line, then `chmod 600 .env`. The secrets are not in git, so keep a copy of this file somewhere safe.
4. Install the deploy command: `sudo install -m 0755 -o root -g root /srv/gateway/ops/vm-deploy /usr/local/bin/vm-deploy`.
5. Make one key pair per repo (`ssh-keygen -t ed25519 -f gateway-deploy -C gh-deploy-gateway`). The public half goes into `authorized_keys` and the private half into the `production` environment in GitHub, as shown under [Credentials](#credentials).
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

`status` prints the state file and the running containers. The **deploy** workflow in the Actions tab can do the same `deploy` and `rollback`.

On the VM, with my own login, I can also roll back to any version I know:

```bash
cd /srv/gateway
cat /srv/deploy/gateway.state         # current= and previous=, each "<sha> <image>"
scripts/deploy.sh <full sha> --image ghcr.io/raghavendra1729-cell/llm-gateway:sha-<full sha>
scripts/deploy.sh <older full sha> --image <its image> --allow-older
```

With `--check-proxy` it also asks Caddy for `/health` and `/metrics`. Every deploy, refusal and rollback is a line in `/srv/deploy/deploys.log`, and the output of the last run over ssh is in `/srv/deploy/gateway.last.log`.

### When a rollback fails

Exit code 2 means the gateway may be down. Read `docker compose logs gateway` and the last log, look for a good image with `docker images ghcr.io/raghavendra1729-cell/llm-gateway`, and start it with `deploy.sh <its sha> --image <ref> --allow-older`.

## Migrations

The schema is numbered SQL files in `app/db/migrations`, applied when the gateway starts and recorded in `schema_migrations`. A rollback does not undo a migration, so I write each one so that the previous version still works on the new schema (add first, remove later). To go back further I restore the dump that `deploy.sh` took before ([OPERATIONS.md](OPERATIONS.md#backups-and-restore)).

## What I ran

On the server:

- **A release that cannot start** (2026-12-16). I pushed a commit that passes CI but points at a providers file that does not exist. `deploy.sh` saw the container restarting and put the previous image back after 21 s, the run was red, and the public site was on the old version. I reverted the commit with a normal push, which was live about 4 minutes after `git push`.
- **Speed.** The first pull-by-digest deploy took 24 s, later ones 6 to 20 s, and the one that added the monitoring stack 36 s. Building Diablo on the server, as I did before, took about 5 minutes.
- **The deploy key.** From my Mac, `status` worked. `id`, `ls /; id` and an ssh port forward were refused, and so was the Diablo key asking for the gateway image.
- **Refusals, the lock and rollbacks.** A commit older than the running one was refused, a Diablo deploy waited for the lock and then went on, and both apps went back to an older image and forward again.
- **A reboot for a new kernel** (December 2026), after I had taken fresh backups and tested them by restoring them. Both sites were ready again within 54 s and all 15 containers came back by themselves.
- **One question through both apps.** Diablo's answer came back with sources, and both logs had the same request id.

The first real run also found a bug that my tests with a fake `docker` had not: a rollback checked out the old commit first, so that commit's older `deploy.sh` ran and did not know `--image`. Now a rollback runs the `deploy.sh` that is on the host.
