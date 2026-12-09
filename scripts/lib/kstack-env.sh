# Sourced by kstack shell scripts. Same contract as scripts/lib/kstack_env.py:
# a key comes from the environment first, then from
# ${XDG_CONFIG_HOME:-~/.config}/kstack/env. No site values live in this repo.
#   kstack_get KEY            print the value or exit 1 with a clear error
#   kstack_get KEY optional   print the value or nothing
kstack_config_path() { printf '%s/kstack/env\n' "${XDG_CONFIG_HOME:-$HOME/.config}"; }

kstack_get() {
  local key="$1" mode="${2:-required}" val="${!1:-}" file
  file="$(kstack_config_path)"
  if [[ -z "${val// /}" && -r "$file" ]]; then
    val="$(sed -nE "s/^[[:space:]]*(export[[:space:]]+)?${key}[[:space:]]*=[[:space:]]*//p" "$file" | tail -n1)"
    val="${val%"${val##*[![:space:]]}"}"
    if [[ "$val" =~ ^\"(.*)\"$ || "$val" =~ ^\'(.*)\'$ ]]; then val="${BASH_REMATCH[1]}"; fi
  fi
  if [[ -n "${val// /}" ]]; then printf '%s\n' "$val"; return 0; fi
  [[ "$mode" == optional ]] && return 0
  echo "kstack: $key is not set; export it or add it to $file (see config/kstack.env.example)" >&2
  return 1
}
