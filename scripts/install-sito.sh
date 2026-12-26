#!/usr/bin/env bash
# Install the pinned sito (https://github.com/kamilrybacki/sito) as ~/.local/bin/sito. Idempotent.
# redact.py in jev/jev_gate and in packages/use-jev runs it to mask secrets before text goes to Jev.
# packages/use-jev/Dockerfile pins the same version and checksums; jev/tests compares the two.
set -euo pipefail

version=1.5.0
case "$(uname -s)-$(uname -m)" in
  Linux-x86_64) target=x86_64-unknown-linux-musl
    sum=ef702c1daf7766b97abf770ec475400de015aa0916742508c5955bf51271796b ;;
  Linux-aarch64 | Linux-arm64) target=aarch64-unknown-linux-musl
    sum=5f821d132de230dd0feee583679d08e2f1ee082a92ee176bf2f08e588c6de822 ;;
  Darwin-x86_64) target=x86_64-apple-darwin
    sum=faa41bd1d74a8bc9909b730c5dfed0a1a0b22b20e66a82fe9080100baed5f1fa ;;
  Darwin-arm64) target=aarch64-apple-darwin
    sum=1b6535ae356e3a8cba6920531e25006146afd15566c767b5169308bc1c44315a ;;
  *) echo "install-sito: no program for $(uname -s) on $(uname -m)" >&2; exit 1 ;;
esac

bin="$HOME/.local/bin/sito"
if [[ -x "$bin" && "$("$bin" --version 2>/dev/null)" == "sito $version" ]]; then
  echo "sito $version is installed"
  exit 0
fi

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
curl --proto '=https' -fsSL --retry 3 -o "$tmp/sito.tar.gz" \
  "https://github.com/kamilrybacki/sito/releases/download/v$version/sito-$target.tar.gz"
if command -v sha256sum >/dev/null 2>&1; then found="$(sha256sum "$tmp/sito.tar.gz")"; else found="$(shasum -a 256 "$tmp/sito.tar.gz")"; fi
if [[ "${found%% *}" != "$sum" ]]; then
  echo "install-sito: wrong checksum for sito-$target.tar.gz" >&2
  exit 1
fi
tar -xzf "$tmp/sito.tar.gz" -C "$tmp" ./sito
mkdir -p "$(dirname "$bin")"
# Not written in place, because a hook may be running the old one.
install -m 755 "$tmp/sito" "$bin.new"
mv -f "$bin.new" "$bin"
echo "sito $version installed as $bin"
