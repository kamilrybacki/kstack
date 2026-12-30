#!/usr/bin/env bash
# Install PaperDraw on this host. Idempotent.
#
#   bash packages/paperdraw/install.sh
#
# Downloads the version in UPSTREAM.json (upstream.py checks every file) and puts it with kstack's
# interface/installed.py into
#   ${KSTACK_PAPERDRAW_HOME:-${XDG_DATA_HOME:-~/.local/share}/kstack/paperdraw}
# builds a venv there and links ${KSTACK_BIN_DIR:-~/.local/bin}/paperdraw. After that it needs
# neither this checkout nor the network.
#
# It does NOT touch ~/.claude/skills or ~/.codex/skills (Splicedock owns skills), and it never runs a model.
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
repo="$(cd "$here/../.." && pwd)"
abspath() { python3 -c 'import os,sys; print(os.path.abspath(os.path.expanduser(sys.argv[1])))' "$1"; }
dest="$(abspath "${KSTACK_PAPERDRAW_HOME:-${XDG_DATA_HOME:-$HOME/.local/share}/kstack/paperdraw}")"
bin_dir="$(abspath "${KSTACK_BIN_DIR:-$HOME/.local/bin}")"
marker=".kstack-paperdraw"
die() { echo "paperdraw: $*" >&2; exit 1; }

# Never mutate anything that is not ours: no symlinked roots, no overlap with this checkout,
# and a non-empty folder must carry our marker before its contents are replaced.
[[ ! -L "$dest" ]] || die "$dest is a symlink; refusing"
[[ ! -L "$dest/.venv" ]] || die "$dest/.venv is a symlink; refusing"
case "$repo/" in "$dest"/*) die "$dest contains this checkout; refusing" ;; esac
case "$dest/" in "$repo"/*) die "$dest is inside this checkout; refusing" ;; esac
[[ "$dest" != "/" && "$dest" != "$HOME" ]] || die "refusing to install into $dest"
if [[ -d "$dest" && -n "$(ls -A "$dest")" && ! -f "$dest/$marker" ]]; then
  die "$dest is not empty and has no $marker; refusing to replace its contents"
fi
if [[ -e "$bin_dir/paperdraw" || -L "$bin_dir/paperdraw" ]]; then
  # ours = a link to a bin/paperdraw inside an installation that carries the marker
  [[ -L "$bin_dir/paperdraw" && -f "$(dirname "$(dirname "$(readlink "$bin_dir/paperdraw")")")/$marker" ]] \
    || die "$bin_dir/paperdraw exists and is not a paperdraw link; refusing"
fi

mkdir -p "$(dirname "$dest")" "$bin_dir"
stage="$(mktemp -d "$dest.stage.XXXXXX")"
trap 'rm -rf "$stage"' EXIT
python3 "$here/upstream.py" "$stage"
cp "$here/installed.py" "$stage/interface/installed.py"
mkdir -p "$stage/bin"
cp "$here/bin/paperdraw" "$stage/bin/paperdraw"
chmod 0755 "$stage/bin/paperdraw"
cp "$here/UPSTREAM.json" "$here/NOTICE.md" "$stage/"
: > "$stage/$marker"

# Swap: everything except the venv is replaced only after the new tree is complete.
mkdir -p "$dest"
find "$dest" -mindepth 1 -maxdepth 1 ! -name .venv -exec rm -rf {} +
find "$stage" -mindepth 1 -maxdepth 1 -exec mv {} "$dest/" \;

stamp="$(python3 -c 'import hashlib,sys; print(hashlib.sha256(open(sys.argv[1],"rb").read()).hexdigest())' "$dest/requirements.txt")"
py="$dest/.venv/bin/python"
if [[ ! -x "$py" || "$(cat "$dest/.venv/.requirements.sha256" 2>/dev/null)" != "$stamp" ]]; then
  python3 -m venv "$dest/.venv"
  env -u PIP_TARGET -u PIP_PREFIX -u PIP_USER -u PIP_ROOT -u PIP_REQUIRE_VIRTUALENV PIP_CONFIG_FILE=/dev/null \
    "$py" -m pip install --quiet --disable-pip-version-check -r "$dest/requirements.txt"
  "$py" -c 'import pymupdf, fontTools, PIL, numpy, matplotlib' || die "dependencies did not land in $dest/.venv"
  echo "$stamp" > "$dest/.venv/.requirements.sha256"
fi

ln -sfn "$dest/bin/paperdraw" "$bin_dir/paperdraw"
echo "paperdraw installed in $dest (run: paperdraw doctor)"
