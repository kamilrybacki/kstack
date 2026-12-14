# Sourced by agents-sync.sh / agents-check.sh (cwd = kstack root, $RS set).
# mcp_generate <claudecode|codexcli|opencode|antigravity-cli> [rulesync flags...]
#   Copies the rulesync sources to a temp dir, pins the splicedock server to this
#   host (claude-home.py render-mcp) and runs `rulesync generate -g` for the MCP
#   feature from there, so the committed .rulesync/mcp.jsonc stays host-neutral.
#   App-managed servers (config/mcp-app-managed.txt, scripts/mcp_keep.py) are
#   kept: a sync saves and restores them, a --check compares a copy without them.
# native_path <path>: the path as the native OS spells it. rulesync rejects the
# C:/Users/... form Git Bash (MSYS) hands to Windows programs ("outputRoot must
# be a normalized absolute path"), so convert to C:\Users\... there.
native_path() {
  case "$(uname -s)" in
    MINGW*|MSYS*|CYGWIN*) cygpath -w "$1" ;;
    *) printf '%s\n' "$1" ;;
  esac
}

mcp_live_config() {
  case "$1" in
    codexcli) echo ".codex/config.toml" ;;
    claudecode) echo ".claude.json" ;;
    opencode) echo ".config/opencode/opencode.jsonc" ;;
    antigravity-cli) echo ".gemini/config/mcp_config.json" ;;
  esac
}

mcp_generate() {
  local target="$1"; shift
  local rs stage rc=0 home rel check=0 keep a
  rs="$(cd "$(dirname "$RS")" && pwd)/$(basename "$RS")"
  home="${HOME_DIR:-$HOME}"
  rel="$(mcp_live_config "$target")"
  for a in "$@"; do [ "$a" = "--check" ] && check=1; done
  case "$target" in
    claudecode|codexcli) keep="$(python3 scripts/mcp_keep.py names "$target")" || return 1 ;;
    *) keep="" ;;  # no app-managed servers outside Claude Code / Codex
  esac
  # rulesync cannot parse a 0-byte config (agy ships an empty mcp_config.json).
  if [ "$check" = 0 ] && [ -f "$home/$rel" ] && [ ! -s "$home/$rel" ]; then
    echo '{}' > "$home/$rel"
  fi
  stage="$(mktemp -d)"
  cp -a .rulesync rulesync.jsonc "$stage/"
  python3 scripts/claude-home.py render-mcp "$stage/.rulesync/mcp.jsonc" "$target" >/dev/null \
    || { rm -rf "$stage"; return 1; }
  if [ -z "$keep" ] || [ ! -f "$home/$rel" ]; then
    (cd "$stage" && "$rs" generate -g --targets "$target" --features mcp "$@") || rc=$?
  elif [ "$check" = 1 ]; then
    # Compare against a copy of the live config without the app-managed servers.
    python3 scripts/mcp_keep.py strip "$target" "$home/$rel" "$stage/home/$rel" || rc=$?
    [ "$rc" = 0 ] && { (cd "$stage" && HOME_DIR="$(native_path "$stage/home")" "$rs" generate -g --targets "$target" --features mcp "$@") || rc=$?; }
  else
    python3 scripts/mcp_keep.py extract "$target" "$home/$rel" "$stage/kept" || rc=$?
    [ "$rc" = 0 ] && { (cd "$stage" && "$rs" generate -g --targets "$target" --features mcp "$@") || rc=$?; }
    [ "$rc" = 0 ] && { python3 scripts/mcp_keep.py restore "$target" "$home/$rel" "$stage/kept" || rc=$?; }
  fi
  rm -rf "$stage"
  return "$rc"
}
