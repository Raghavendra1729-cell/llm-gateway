#!/usr/bin/env bash
# First-time setup of an Ubuntu 24.04 VM (Oracle Cloud, aarch64). Run once over ssh as the
# normal user (not root); it uses sudo. Safe to run again.
#   REPO_URL=https://github.com/<owner>/<repo>.git bash vm-setup.sh
set -euo pipefail

REPO_URL="${REPO_URL:?set REPO_URL to the public clone URL of the repo}"
APP_DIR=/srv/gateway
SWAP_FILE=/swapfile

[ "$(id -u)" -ne 0 ] || { echo "run as the normal user, not root" >&2; exit 1; }

install_docker() {
  if docker compose version >/dev/null 2>&1; then
    echo "docker and the compose plugin are already installed"
    return
  fi
  sudo apt-get update
  sudo apt-get install -y ca-certificates curl git
  sudo install -m 0755 -d /etc/apt/keyrings
  sudo curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
  sudo chmod a+r /etc/apt/keyrings/docker.asc
  # shellcheck source=/dev/null
  echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo "$VERSION_CODENAME") stable" |
    sudo tee /etc/apt/sources.list.d/docker.list >/dev/null
  sudo apt-get update
  sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
}

add_to_docker_group() {
  if id -nG "$USER" | tr ' ' '\n' | grep -qx docker; then
    echo "$USER is already in the docker group"
  else
    sudo usermod -aG docker "$USER"
    echo "added $USER to the docker group: log out and in again before using docker without sudo"
  fi
}

# Oracle's Ubuntu images ship iptables rules that reject everything except ssh.
open_web_ports() {
  local port reject_at
  for port in 80 443; do
    if ! sudo iptables -C INPUT -p tcp --dport "$port" -m conntrack --ctstate NEW -j ACCEPT 2>/dev/null; then
      # The accept rule has to come before the REJECT rule at the end of the chain.
      reject_at=$(sudo iptables -L INPUT --line-numbers -n | awk '$2 == "REJECT" {print $1; exit}')
      if [ -n "$reject_at" ]; then
        sudo iptables -I INPUT "$reject_at" -p tcp --dport "$port" -m conntrack --ctstate NEW -j ACCEPT
      else
        sudo iptables -A INPUT -p tcp --dport "$port" -m conntrack --ctstate NEW -j ACCEPT
      fi
    fi
  done
  sudo DEBIAN_FRONTEND=noninteractive apt-get install -y iptables-persistent
  sudo netfilter-persistent save
}

make_swap() {
  if swapon --show=NAME --noheadings | grep -qx "$SWAP_FILE"; then
    echo "swap file is already on"
    return
  fi
  if [ ! -f "$SWAP_FILE" ]; then
    sudo fallocate -l 2G "$SWAP_FILE"
    sudo chmod 600 "$SWAP_FILE"
    sudo mkswap "$SWAP_FILE"
  fi
  sudo swapon "$SWAP_FILE"
  grep -q "^$SWAP_FILE " /etc/fstab || echo "$SWAP_FILE none swap sw 0 0" | sudo tee -a /etc/fstab >/dev/null
}

clone_repo() {
  sudo mkdir -p "$APP_DIR"
  sudo chown "$USER":"$USER" "$APP_DIR"
  if [ -d "$APP_DIR/.git" ]; then
    echo "$APP_DIR is already a clone"
  else
    git clone "$REPO_URL" "$APP_DIR"
  fi
}

# The networks shared with Diablo: edge (Caddy and Diablo) and monitor (Prometheus and Diablo). The
# docker group does not apply to this shell yet when it was just added, so fall back to sudo.
create_shared_networks() {
  local d=docker net
  docker info >/dev/null 2>&1 || d="sudo docker"
  for net in edge monitor; do
    $d network inspect "$net" >/dev/null 2>&1 || $d network create "$net" >/dev/null
    echo "docker network $net is there"
  done
}

# State and backup folders shared by both apps (Diablo's vm-setup.sh makes the same ones):
# /srv/deploy holds the deploy lock, the state files and deploys.log, /srv/backups the database dumps.
make_deploy_dirs() {
  local dir
  for dir in /srv/deploy /srv/backups; do
    sudo mkdir -p "$dir"
    sudo chown "$USER":"$USER" "$dir"
    sudo chmod 750 "$dir"
    echo "$dir is there (owner $USER, mode 750)"
  done
}

install_docker
add_to_docker_group
open_web_ports
make_swap
clone_repo
create_shared_networks
make_deploy_dirs

cat <<MSG

Done. Still to do by hand:
  1. cp $APP_DIR/.env.example $APP_DIR/.env, fill it in, chmod 600 $APP_DIR/.env
     (the Settings table in docs/DEPLOYMENT.md lists the values the prod setup needs). Also add the COMPOSE_FILE line from
     .env.example, so a plain "docker compose" in $APP_DIR uses the prod files and not the dev stack.
  2. In the Oracle console, allow ingress on 80 and 443 in the subnet security list
  3. Install the deploy command (a root-owned copy, so the deploy keys cannot change what they run):
       sudo install -m 0755 -o root -g root $APP_DIR/ops/vm-deploy /usr/local/bin/vm-deploy
     Do it again whenever ops/vm-deploy changes in the repo.
  4. Make one deploy key per repo (on my laptop: ssh-keygen -t ed25519 -f <name> -N ""), put the public
     key on this VM in ~/.ssh/authorized_keys, one line per app, and the private key in that repo's
     GitHub secrets. The forced command fixes the app, so a key can only deploy its own repo:
       restrict,command="/usr/local/bin/vm-deploy gateway" <PUBLIC KEY OF THE GATEWAY DEPLOY KEY> gh-deploy-gateway
       restrict,command="/usr/local/bin/vm-deploy diablo" <PUBLIC KEY OF THE DIABLO DEPLOY KEY> gh-deploy-diablo
  5. Deploys now come from CI (the deploy job). By hand, with an image CI has pushed:
       cd $APP_DIR && scripts/deploy.sh <full commit sha> --image ghcr.io/raghavendra1729-cell/llm-gateway@sha256:<digest>
MSG
