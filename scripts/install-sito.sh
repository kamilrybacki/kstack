#!/usr/bin/env bash
# Install the pinned sito (https://github.com/kamilrybacki/sito) as ~/.local/bin/sito. Idempotent.
# redact.py in jev/jev_gate and in packages/use-jev runs it to mask secrets before text goes to Jev.
# packages/use-jev/Dockerfile pins the same version and checksums; jev/tests compares the two.
set -euo pipefail

version=1.7.0
case "$(uname -s)-$(uname -m)" in
  Linux-x86_64) target=x86_64-unknown-linux-musl
    sum=151214113c580b509aa3115a4bf1e34189d1eba4f66a8184979bc1522279f58c ;;
  Linux-aarch64 | Linux-arm64) target=aarch64-unknown-linux-musl
    sum=b6d070e037d00ccf21bfbb23b41eb2b8416b5e1f1333ba5b71bfdb0a4d887b82 ;;
  Darwin-x86_64) target=x86_64-apple-darwin
    sum=843d5742a074302c3e79bed7d6a7f448ce8c2da8ba11169602a7c661e88ac8f1 ;;
  Darwin-arm64) target=aarch64-apple-darwin
    sum=bf6a638e1001659d5c00033f6cbaf09f4f143b63bebae6425e05373274603933 ;;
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
