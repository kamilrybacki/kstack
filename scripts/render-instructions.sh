#!/usr/bin/env bash
# Render the agent INSTRUCTION files from .rulesync/rules/ into <outdir>, touching
# nothing outside it (no ~/.claude, ~/.codex or ~/.pi). Used by the hub image build
# (hub/Dockerfile) and by the tests; the local `npm run agents:sync` renders the same
# files straight into the live home directories.
#
#   scripts/render-instructions.sh <outdir>
#
# Output (the only files, anything else is an error):
#   <outdir>/claude/CLAUDE.md   rulesync target claudecode (global file)
#   <outdir>/codex/AGENTS.md    rulesync target codexcli
#   <outdir>/pi/AGENTS.md       rulesync target pi
#
# Rules only: no MCP config (that needs a per-host render and a receiver adapter).
# Env: RS overrides the rulesync binary (default ./node_modules/.bin/rulesync).
set -euo pipefail
cd "$(dirname "$0")/.."   # kstack root (holds .rulesync/ + rulesync.jsonc)

out="${1:-}"
[ -n "$out" ] || { echo "usage: $0 <outdir>" >&2; exit 2; }
RS="${RS:-./node_modules/.bin/rulesync}"
[ -x "$RS" ] || { echo "rulesync not installed (run: npm ci): $RS" >&2; exit 1; }

# Spelled the way the native OS wants it: rulesync rejects the C:/Users/... form Git Bash hands out.
native_path() {
  case "$(uname -s)" in
    MINGW*|MSYS*|CYGWIN*) cygpath -w "$1" ;;
    *) printf '%s\n' "$1" ;;
  esac
}

stage="$(mktemp -d)"
trap 'rm -rf "$stage"' EXIT
mkdir -p "$stage/home" "$stage/codex" "$stage/pi"

# HOME_DIR is rulesync's own override for the -g (global) root: a fake home, never the real one.
HOME="$stage/home" HOME_DIR="$(native_path "$stage/home")" "$RS" generate -g --targets claudecode --features rules >/dev/null
"$RS" generate --targets codexcli --features rules -o "$(native_path "$stage/codex")" >/dev/null
"$RS" generate --targets pi --features rules -o "$(native_path "$stage/pi")" >/dev/null

# rulesync may grow extra outputs (memories, rules dirs) across versions: fail on any file
# that is not one of the three mapped instruction files instead of shipping it by accident.
expected="$(printf '%s\n' codex/AGENTS.md home/.claude/CLAUDE.md pi/AGENTS.md)"
actual="$(cd "$stage" && find . -type f -o -type l | sed 's|^\./||' | LC_ALL=C sort)"
if [ "$actual" != "$expected" ]; then
  echo "rulesync wrote an unexpected set of files:" >&2
  printf '%s\n' "$actual" >&2
  exit 1
fi
for f in $expected; do
  [ -s "$stage/$f" ] || { echo "rulesync wrote an empty file: $f" >&2; exit 1; }
done

# Replace the three subtrees as a whole so a stale file from an earlier render cannot linger.
mkdir -p "$out"
rm -rf "$out/claude" "$out/codex" "$out/pi"
mkdir -p "$out/claude" "$out/codex" "$out/pi"
cp "$stage/home/.claude/CLAUDE.md" "$out/claude/CLAUDE.md"
cp "$stage/codex/AGENTS.md" "$out/codex/AGENTS.md"
cp "$stage/pi/AGENTS.md" "$out/pi/AGENTS.md"
echo "rendered 3 instruction files into $out"
