#!/usr/bin/env bash
# Link the splicedock helpers into ~/.local/bin. Idempotent. Run by
# `npm run agents:sync`; does NOT fetch the token (run splicedock-token-sync).
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# hub_owns_helpers reads the flag from the env AND the kstack env file; agents-sync.sh
# calls this script without passing the flag, so the env alone would miss it.
. "$here/../scripts/lib/host-tools.sh"
bin_dir="$HOME/.local/bin"
mkdir -p "$bin_dir"
# A host the hub ships these three to (KSTACK_HUB_OWNS_HELPERS=1) must not get
# symlinks there: the receiver refuses to write through a symlinked target.
if ! hub_owns_helpers; then
  ln -sfn "$here/splicedock-headers" "$bin_dir/splicedock-headers"
  ln -sfn "$here/splicedock-token-sync" "$bin_dir/splicedock-token-sync"
  ln -sfn "$here/codex-splicedock" "$bin_dir/codex-splicedock"
fi
ln -sfn "$here/splicedock-stdio" "$bin_dir/splicedock-stdio"

# Pre-rename leftovers (the gateway was called cellarette until 2026-11):
# drop the old helper links and move the token dir, leaving a compat symlink.
for old in cellarette-headers cellarette-token-sync codex-cellarette; do
  [ -L "$bin_dir/$old" ] && rm -f "$bin_dir/$old"
done
cfg="${XDG_CONFIG_HOME:-$HOME/.config}"
if [ -d "$cfg/cellarette" ] && [ ! -L "$cfg/cellarette" ] && [ ! -e "$cfg/splicedock" ]; then
  mv "$cfg/cellarette" "$cfg/splicedock"
  ln -s splicedock "$cfg/cellarette"
  echo "splicedock: moved $cfg/cellarette -> $cfg/splicedock"
fi
