#!/usr/bin/env bash
# Build the kstack packages and wire them into this host. Idempotent.
#
#   npm run packages:install            # build + link + user systemd units
#   npm run packages:install -- --no-systemd
#
# What it does:
#   1. npm ci + build for packages/herdr-work and packages/herdr-handoff
#   2. links ~/.local/bin/work to the herdr-work CLI
#   3. installs user units: kstack-hooks-sync.{path,service}, herdr-work.service
#      (enables the hooks watcher; herdr-work only if it was already enabled)
# use-jev is not installed here: it runs in-cluster from ghcr.io/kamilrybacki/use-jev.
set -euo pipefail
cd "$(dirname "$0")/.."
root="$PWD"
systemd=1
[[ "${1:-}" == "--no-systemd" ]] && systemd=0

for p in herdr-work herdr-handoff; do
  echo "== build $p"
  (cd "packages/$p" && npm ci --no-audit --no-fund --silent && npm run --silent build)
done

mkdir -p "$HOME/.local/bin"
ln -sfn "$root/packages/herdr-work/dist/src/cli.js" "$HOME/.local/bin/work"

if [[ $systemd -eq 1 ]] && command -v systemctl >/dev/null 2>&1; then
  unit_dir="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
  mkdir -p "$unit_dir"
  # Units from the dotfiles era point at ~/Code/dotfiles; retire them.
  for old in dotfiles-hooks-sync.path dotfiles-hooks-sync.service; do
    if [[ -e "$unit_dir/$old" ]]; then
      systemctl --user disable --now "$old" >/dev/null 2>&1 || true
      rm -f "$unit_dir/$old"
    fi
  done
  cp hooks/systemd/kstack-hooks-sync.path hooks/systemd/kstack-hooks-sync.service "$unit_dir/"
  cp packages/herdr-work/systemd/herdr-work.service "$unit_dir/"
  systemctl --user daemon-reload
  systemctl --user enable --now kstack-hooks-sync.path
  if systemctl --user is-enabled --quiet herdr-work.service; then
    systemctl --user restart herdr-work.service
  fi
fi
echo "kstack packages installed."
