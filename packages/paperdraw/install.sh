#!/usr/bin/env bash
# Install the vendored PaperDraw harness on this host. Idempotent.
#
#   bash packages/paperdraw/install.sh
#
# Copies upstream/ plus kstack's interface/installed.py into
#   ${KSTACK_PAPERDRAW_HOME:-${XDG_DATA_HOME:-~/.local/share}/kstack/paperdraw}
# builds a venv there and links ~/.local/bin/paperdraw. The copy is self-contained,
# so nothing depends on where this checkout lives.
#
# It does NOT touch ~/.claude/skills or ~/.codex/skills (Splicedock owns skills).
# Agents find the harness through the `paperdraw` launcher and the instruction rule
# .rulesync/rules/65-paperdraw.md. It never runs a model.
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
dest="${KSTACK_PAPERDRAW_HOME:-${XDG_DATA_HOME:-$HOME/.local/share}/kstack/paperdraw}"
bin_dir="${KSTACK_BIN_DIR:-$HOME/.local/bin}"

python3 "$here/manifest.py" || { echo "paperdraw: vendored tree drifted from MANIFEST.sha256; refusing to install" >&2; exit 1; }

mkdir -p "$dest" "$bin_dir"
# Replace everything except the venv, so a re-run picks up upstream deletions.
find "$dest" -mindepth 1 -maxdepth 1 ! -name .venv -exec rm -rf {} +
cp -a "$here/upstream/." "$dest/"
cp "$here/installed.py" "$dest/interface/installed.py"
mkdir -p "$dest/bin"
cp "$here/bin/paperdraw" "$dest/bin/paperdraw"
chmod 0755 "$dest/bin/paperdraw"
cp "$here/UPSTREAM.json" "$here/NOTICE.md" "$dest/"

stamp="$(sha256sum "$dest/requirements.txt" | cut -d' ' -f1)"
if [[ ! -x "$dest/.venv/bin/python" || "$(cat "$dest/.venv/.requirements.sha256" 2>/dev/null)" != "$stamp" ]]; then
  python3 -m venv "$dest/.venv"
  "$dest/.venv/bin/pip" install --quiet --disable-pip-version-check -r "$dest/requirements.txt"
  echo "$stamp" > "$dest/.venv/.requirements.sha256"
fi

ln -sfn "$dest/bin/paperdraw" "$bin_dir/paperdraw"
echo "paperdraw installed in $dest (run: paperdraw doctor)"
