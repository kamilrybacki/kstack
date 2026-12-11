#!/usr/bin/env python3
"""Regenerate ``plugins/manifest.json`` from a live HOME (read-only).

The manifest is the hub's source of truth for 1:1 plugin sync. This script reads, and
only reads:

  * ``~/.claude/plugins/installed_plugins.json``   (scope "user" entries: version, gitCommitSha)
  * ``~/.claude/plugins/known_marketplaces.json``  (github marketplaces only)
  * ``~/.claude/settings.json``                    (``enabledPlugins``, ``extraKnownMarketplaces``)
  * ``~/.codex/config.toml``                       (``[plugins.*]`` enabled tables)

It never reads plugin option values, auth files or ``~/.claude.json``, never calls a CLI,
and never copies ``installPath`` / ``installLocation`` (they contain the home path).

Usage:
  python3 scripts/plugins-capture.py [--home DIR] [--output PATH] [--npm NAME@VERSION[:BIN,BIN]]...

Without ``--output`` the manifest goes to stdout. When ``--output`` names an existing manifest
and no ``--npm`` is given, its ``npm`` section is carried over (npm pins are not observable
from the plugin files).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from kstack_apply import plugins  # noqa: E402
from kstack_apply.protocol import ProtocolError  # noqa: E402

CODEX_BUILTIN = 'openai-curated'


class CaptureError(Exception):
    """The live state cannot be expressed as a valid manifest."""


def parse_npm(specs) -> dict:
    """Parse ``name@version[:bin,bin]`` pins into the manifest ``npm`` section."""
    result = {}
    for spec in specs:
        body, _, bins = spec.partition(':')
        name, at, version = body.rpartition('@')
        bin_names = [item for item in bins.split(',') if item] if bins else [name]
        if (not at or not plugins.valid_name(name) or not plugins.valid_semver(version)
                or not all(plugins.valid_name(item) for item in bin_names)):
            raise CaptureError(f'invalid npm pin: {spec!r}')
        result[name] = {'version': version, 'bin': bin_names}
    return result


def _github_marketplaces(home: Path, warnings: list[str]) -> dict:
    known = plugins._load_json(home / '.claude/plugins/known_marketplaces.json') or {}
    settings = plugins._load_json(home / '.claude/settings.json') or {}
    extra = settings.get('extraKnownMarketplaces')
    sources = {}
    for name, entry in list((extra if isinstance(extra, dict) else {}).items()) + list(known.items()):
        source = entry.get('source') if isinstance(entry, dict) else None
        sources[name] = source if isinstance(source, dict) else {}
    markets = {}
    for name in sorted(sources):
        source = sources[name]
        if source.get('source') == 'github' and plugins.valid_name(name) and plugins.valid_repo(source.get('repo')):
            markets[name] = {'repo': source['repo']}
        else:
            warnings.append(f'skipped marketplace {name}: not a github marketplace with a valid repo')
    return markets


def _capture_claude(home: Path, warnings: list[str], unmanaged=()) -> dict:
    plugin_map, _ = plugins._read_claude(home)
    markets = _github_marketplaces(home, warnings)
    markets.update({name: {'unmanaged': True} for name in unmanaged})
    kept = {}
    for plugin_id in sorted(plugin_map):
        if markets.get(plugin_id.split('@')[1], {}).get('unmanaged'):
            continue
        if plugin_id.split('@')[1] not in markets:
            warnings.append(f'skipped plugin {plugin_id}: its marketplace is not captured')
            continue
        kept[plugin_id] = plugin_map[plugin_id]
    return {'marketplaces': markets, 'plugins': kept}


def _capture_codex(home: Path, warnings: list[str], unmanaged=()):
    config = home / '.codex/config.toml'
    if not config.is_file():
        return None
    kept = {}
    for plugin_id in sorted(plugins._read_codex_plugins(config)):
        if plugin_id.split('@')[1] in unmanaged:
            continue
        if plugin_id.split('@')[1] != CODEX_BUILTIN:
            warnings.append(f'skipped codex plugin {plugin_id}: only the built-in {CODEX_BUILTIN} marketplace is known')
            continue
        kept[plugin_id] = {'enabled': True}
    markets = {CODEX_BUILTIN: {'implicit': True}}
    markets.update({name: {'unmanaged': True} for name in unmanaged})
    return {'marketplaces': markets, 'plugins': kept}


def capture(home, npm: dict, unmanaged=None) -> tuple[dict, list[str]]:
    """Build and validate the manifest for ``home``; returns ``(manifest, warnings)``.

    ``unmanaged`` maps a harness to marketplace names the hub must leave alone: they are
    written as ``{"unmanaged": true}`` and their plugins are not captured.
    """
    root, warnings, unmanaged = Path(home), [], unmanaged or {}
    manifest = {'version': 1, 'claude': _capture_claude(root, warnings, unmanaged.get('claude', ()))}
    codex = _capture_codex(root, warnings, unmanaged.get('codex', ()))
    if codex is not None:
        manifest['codex'] = codex
    if npm:
        manifest['npm'] = {name: dict(entry) for name, entry in npm.items()}
    try:
        plugins.check_plugins({'manifest': manifest, 'execute': False})
    except ProtocolError as exc:
        raise CaptureError(f'captured state is not a valid manifest: {exc}') from exc
    return manifest, warnings


def _existing_npm(path: Path) -> dict:
    existing = plugins._load_json(path) or {}
    section = existing.get('npm')
    return section if isinstance(section, dict) else {}


def _existing_unmanaged(path: Path) -> dict:
    existing = plugins._load_json(path) or {}
    result = {}
    for harness in ('claude', 'codex'):
        section = existing.get(harness)
        markets = section.get('marketplaces') if isinstance(section, dict) else None
        if isinstance(markets, dict):
            names = sorted(name for name, entry in markets.items()
                           if isinstance(entry, dict) and entry.get('unmanaged') is True)
            if names:
                result[harness] = names
    return result


def render(manifest: dict) -> str:
    return json.dumps(manifest, indent=2, sort_keys=True) + '\n'


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--home', default=str(Path.home()), help='HOME to read (default: the current one)')
    parser.add_argument('--output', help='write the manifest here instead of stdout')
    parser.add_argument('--npm', action='append', default=[], metavar='NAME@VERSION[:BIN,BIN]',
                        help='pin an npm package (repeatable)')
    args = parser.parse_args(argv)
    try:
        npm = parse_npm(args.npm)
        if not npm and args.output:
            npm = _existing_npm(Path(args.output))
        unmanaged = _existing_unmanaged(Path(args.output)) if args.output else {}
        manifest, warnings = capture(args.home, npm, unmanaged)
    except CaptureError as exc:
        print(f'plugins-capture: {exc}', file=sys.stderr)
        return 1
    for warning in warnings:
        print(f'plugins-capture: warning: {warning}', file=sys.stderr)
    text = render(manifest)
    if args.output:
        target = Path(args.output)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding='utf-8')
    else:
        sys.stdout.write(text)
    return 0


if __name__ == '__main__':
    sys.exit(main())
