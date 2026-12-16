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

install_docker
add_to_docker_group
open_web_ports
make_swap
clone_repo
create_shared_networks

cat <<MSG

Done. Still to do by hand:
  1. cp $APP_DIR/.env.example $APP_DIR/.env, fill it in, chmod 600 $APP_DIR/.env
     (docs/DEPLOY.md lists the values the prod setup needs)
  2. In the Oracle console, allow ingress on 80 and 443 in the subnet security list
  3. cd $APP_DIR && scripts/deploy.sh <commit sha>
MSG
