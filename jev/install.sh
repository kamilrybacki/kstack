#!/usr/bin/env bash
# Install jev-bridge for the local harnesses (Claude Code, Codex CLI).
# Idempotent. Does NOT touch the API key - run ./jev-key-sync for that.
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
bin_dir="$HOME/.local/bin"
conf_dir="$HOME/.config/jev"

mkdir -p "$bin_dir" "$conf_dir/fragments"
ln -sfn "$here/bin/jev-bridge" "$bin_dir/jev-bridge"
# Compatibility symlink for legacy scripts/sessions referencing jev-gate
ln -sfn "$bin_dir/jev-bridge" "$bin_dir/jev-gate"
ln -sfn "$here/jev-key-sync" "$bin_dir/jev-key-sync"
# Fragments are symlinked one by one so local-only fragments can live alongside.
for fragment in "$here"/fragments/*.md; do
  ln -sfn "$fragment" "$conf_dir/fragments/$(basename "$fragment")"
done

python3 "$here/register_hooks.py" "$@"
case " $* " in
  *" --remove "* | *" --dry-run "*) ;;
  # Without it redact.py still masks known patterns, so this must not stop the installation.
  *) bash "$here/../scripts/install-sito.sh" ||
    echo "WARNING: sito is not installed, only known patterns are masked before text goes to Jev" >&2 ;;
esac
echo "jev-bridge installed (compat symlink: jev-gate). Key: $( [[ -s $conf_dir/api_key || -n ${TYPESAFE_API_KEY:-} ]] && echo present || echo 'MISSING - run jev-key-sync')"
