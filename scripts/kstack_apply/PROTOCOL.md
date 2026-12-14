# kstack-apply protocol v1

`python3 -m kstack_apply` (with `scripts` on `PYTHONPATH`) or the executable
`scripts/kstack-apply` consumes stdin. Arguments are ignored, including arguments
from an SSH forced command. Python 3.10+ and the standard library are sufficient;
verification additionally requires OpenSSH `ssh-keygen` with SSH signing support.
This receiver never runs bundle programs or sync scripts.

## Envelope and authentication

The binary envelope is:

1. An unsigned four-byte big-endian header length, followed by that many bytes.
2. An unsigned four-byte big-endian signature length, followed by that many bytes.
3. The remaining bytes: an **uncompressed tar** for apply/rollback; status/recover
   may use zero bytes.

The header is UTF-8 JSON encoded with sorted keys, `separators=(",", ":")`,
`ensure_ascii=True`, and no NaN/infinity values. Duplicate keys, alternate spacing
and truncated fields are rejected. Limits are 1 MiB header, 64 KiB signature,
64 MiB archive/total expanded member sizes, and 10,000 archive members.

Required fields:

```json
{"digest":"sha256:<64 lowercase hex characters>","generation":1,"host":"main-host","issued_at":"2026-01-01T00:00:00Z","managed":{"entries":{},"files":[],"symlinks":[]},"op":"apply","v":1}
```

`v` and `generation` are integers (booleans are rejected). `issued_at` is RFC3339
with a timezone. The archive SHA-256 must equal `digest`; the configured host ID
must equal `host`. `issued_at` is validated for syntax, not used as a freshness
window: the monotonic generation prevents replay.

The signature is the armored output of signing **exactly the header bytes**:

```text
ssh-keygen -Y sign -f <private-key> -n kstack-bundle <header-file>
```

The receiver verifies with:

```text
ssh-keygen -Y verify -f <allowed_signers> -I kstack-hub -n kstack-bundle -s <signature-file>
```

Header bytes are passed to verification on stdin. The allowed-signers file uses
the `kstack-hub` principal. No private signing key belongs on a receiver.

## Configuration and paths

Process environment takes precedence over `${XDG_CONFIG_HOME:-$HOME/.config}/kstack/env`,
using the repository's shared `scripts/lib/kstack_env.py` parser. Required settings:

- `KSTACK_HOST_ID`: for example `main-host`.
- `KSTACK_APPLY_ALLOWED_SIGNERS`: absolute path to the trusted allowed-signers file
  (not needed for local recover).
- `KSTACK_APPLY_STATE_DIR`: optional; defaults to
  `${XDG_STATE_HOME:-$HOME/.local/state}/kstack`.
- `KSTACK_SUBSCRIPTION`: optional local subscription identifier echoed in output.

`HOME` must be explicitly present and absolute. XDG paths and the state directory
must be absolute. No path is inferred from the account database. Tests inject all
three HOME/XDG directories and remove SSH and KSTACK environment overrides.

Managed mappings use `{ "source": "relative/archive/path", "target": "..." }`.
Targets may be absolute or relative to HOME, and must lie below HOME,
XDG_CONFIG_HOME or XDG_STATE_HOME. They may not overlap receiver state, harness
settings, or the OpenCode config directory, with one carve-out: a `*.md` file
directly inside `$XDG_CONFIG_HOME/opencode/agent/` (the suffix check is case
insensitive). A relative `.config/opencode/agent/<name>` target is remapped under
`XDG_CONFIG_HOME` when that differs from `~/.config`; an absolute target is used
as given. Ancestors must be directories rather
than symlinks. Existing unowned targets, directories, duplicate targets and
ancestor/descendant target overlaps are rejected before writes.

`files` copy regular-file content and permission bits, resolving safe internal
archive links. `symlinks` point to the source inside the installed release.
A source must exist in the archive. Files are replaced atomically, never written
through an existing symlink.

`entries` is an object keyed by harness:

```json
{"claude":[{"id":"fixture-hook","event":"stop","program":"/home/example/.local/bin/tool","args":["--message","literal; argument"],"timeout_sec":5,"fail_open":true}],"codex":[]}
```

Supported events are `prompt_submit`, `stop`, `pre_tool_use`, `post_tool_use`,
`session_start` (or their Claude/Codex event names). An optional `matcher` is a
string. IDs must be unique within a harness. Programs and arguments are literal
strings, never pre-rendered shell commands or expanded templates. POSIX rendering
uses shell quoting and `|| :` for fail-open; Windows rendering uses a PowerShell
encoded literal-argv script so cmd.exe cannot interpret argument metacharacters.
Claude timeouts use seconds; Codex timeouts use milliseconds. New entries are
schema-clean, without management markers. Ownership lives in receiver inventory.

Claude uses `$HOME/.claude/settings.json`; Codex uses `$HOME/.codex/hooks.json`.

### Hook adapters for agy, pi and OpenCode (capability `hooks-v2`)

Nonempty lists for `agy`, `pi` and `opencode` are accepted. A receiver acts on one
of these harnesses only when the bundle names it (a key in `entries`) or the
receiver already owns ids for it, so a bundle that omits the key never touches the
file.

- `agy` (`~/.gemini/config/hooks.json`): a lossless merge. Only kstack-owned
  entries are added, replaced or removed; foreign entries, key order and
  formatting are kept. Ownership lives in `inventory.entries.agy`, like claude and
  codex. An empty source file is rendered whole.
- `pi` (`~/.pi/agent/extensions/hooks-registry.ts`) and `opencode`
  (`$XDG_CONFIG_HOME/opencode/plugin/hooks-registry.js`): generated files owned
  whole by kstack, byte-identical to what `scripts/hooks-sync.py` writes (an
  equivalence test pins this). Ownership is the in-file marker plus the ids in
  `inventory.entries.<harness>`. A file without the marker is refused and left
  untouched, unless the receiver runs with `KSTACK_APPLY_ADOPT_GENERATED=1`
  (`1` or `true`), which overwrites it; the previous content is kept by the
  journal before-snapshot and is restored on rollback. An empty desired list
  rewrites an existing file only when it carries the marker and was previously
  owned.
- Drift: every apply records `inventory.generated`, a `{harness: sha256-hex}` map.
  For `pi` and `opencode` it is the digest of the whole file; for `agy` it is the
  digest of the canonical JSON of the kstack-owned top-level values only, so foreign
  entries never count as drift. `status` reports the file path in `drift` when the
  file is missing, unreadable, malformed (agy), or its digest differs, and the hub
  re-applies with a higher generation like for any drifted file. A harness that owns
  ids but has no recorded digest (a receiver upgraded in place) is reported once; the
  repair apply records it. The digests live in the inventory, not the manifest, so
  rollback and manifest identity are unchanged, and a receiver that predates the key
  ignores it. The digest map is recomputed on every apply and is restored with the
  inventory on rollback.
- Host opt-in `KSTACK_HUB_OWNS_HOOKS=1` makes `scripts/hooks-sync.py` skip these three
  targets (also for `--check` and `--remove`; the recorded local agy ids are kept).
  Set it on every host whose subscription covers them, otherwise a differing local
  registry and the hub rewrite each other's output. It does not cover claude or codex:
  `KSTACK_PLUGINS_WRITER=hub` makes `scripts/hooks-sync.py` skip both
  (`~/.claude/settings.json` and `~/.codex/hooks.json`; also for `--check` and `--remove`,
  and the recorded local ids are kept).
- POSIX hook commands for these three harnesses use shell quoting and no
  ` || :`; fail-open is handled by the generated code. Windows uses the same
  PowerShell encoded literal-argv rendering as claude and codex.

### Capability gating

`preflight` carries `features`, a list. This receiver advertises `hooks-v2` and
`opencode-agents-v1` (existing entries in the list are kept; new ones are
appended). The hub reads it from a `status` reply and sends:

- nonempty agy, pi and opencode hooks only when `hooks-v2` is present;
- the OpenCode agent mapping (`opencode/agent/*.md` to
  `.config/opencode/agent`, mode `file`, additive) only when `opencode-agents-v1`
  is present.

Otherwise the hub keeps the older behaviour (empty lists, the mapping dropped) and
records a non-fatal note `receiver_upgrade_needed: ...`. Notes are not part of the
digest or identity. An old receiver never gets a payload it would reject. `plan`
issues a single op without a preflight and assumes no features.

## Safety, adoption and pruning

The complete header, signature, archive topology, managed mappings, existing
inventory and supported harness JSON are validated before persistent installation
writes. Signature verification uses a disposable temporary signature file.

Archives reject absolute names, `..` path components, drive/stream colons,
backslashes, duplicate normalized names, devices, FIFOs and special members.
Link chains must remain inside the release, must not cycle, and hardlinks must
resolve to regular files. Members cannot have file/link ancestors. Internal
symlinks and hardlinks are extracted after regular files, independent of archive
order. Extraction uses a private temporary directory and a rename, never
`extractall` or version-dependent tar filters.

Legacy management keeps the exact `dotfiles-hooks-registry` identity. Commands
from **both** `$HOME/.local/state/dotfiles-hooks-registry/managed.json` and
`$XDG_STATE_HOME/dotfiles-hooks-registry/managed.json` are adopted. Its `claude` and
`codex` arrays contain command strings, not paths: they never grant file ownership.
Existing hook objects carrying `_managedBy: "dotfiles-hooks-registry"` are also
adopted. Legacy files are read without being rewritten.

Managed commands are removed across all events before desired entries are
appended. Unmanaged entry order and original JSON value bytes (including CRLF,
whitespace, key order and escapes) survive merging. Malformed settings fail the
whole plan. Inventory-owned files and links absent from the desired set are
pruned, with before-state backups; unrelated items are never pruned.

## Authoritative ownership

A synced install holds only what the hub defines. Each mapping carries an optional
`mode` inside the signed managed set (older headers without it stay valid):

- `file` (default): an existing target that is not in inventory and differs from the
  bundle is snapshotted into `backups/<tx>` and then overwritten. An identical
  regular file is adopted without a write. A directory at a file target still
  refuses the plan; a symlink at a file target is snapshotted and replaced.
- `exclusive`: the target directory is fully owned. Files in it that the bundle does
  not define are pruned, each with a before-state backup. A nested symlinked
  directory or a special file inside it refuses the plan. A symlink at the target
  of either kind that the inventory does not own also refuses the plan. Exclusive
  roots must sit under an explicit allowlist of kstack-owned directories (skills,
  agents, commands, prompts, rules and extensions of each harness, `.agents/skills`
  and `.local/share/kstack`). Broad directories, a harness root, and any path that
  is or contains a protected path (`.ssh`, `.gnupg`, credentials, sessions,
  history, `.claude.json` and similar) are rejected.

Each harness settings entry has `settings_mode`: `merge` (default; unmanaged JSON
keys and hooks survive) or `authoritative` (the bundle's settings replace the file,
so keys the bundle no longer defines disappear; the old file stays recoverable from
the backup). Hook merging for managed commands is unchanged in both modes.

Never touched under any mode: anything outside the explicit mapping targets and
exclusive directories, including credentials, `auth.json`, sessions, history,
caches and `.claude.json`. Settings-file edits are not part of drift detection; they are
simply replaced or re-merged on the next apply. Generated hook files (agy owned entries, pi,
opencode) are the exception: see "Hook adapters" above.

Status reports candidates in `.local/bin`, `jev/fragments` and the user systemd
directory under the HOME/config roots. Candidates are dangling links pointing
into kstack/cellarette/dotfiles checkouts, or bounded files with a recognized
generated marker. A candidate is informational and is never deleted. Detection
is deliberately conservative and does not infer ownership from a filename.

## State and transactions

State is private (0700 directory, 0600 metadata/backups). Layout:

```text
releases/sha256-<hex>/       # colon-free names also work on Windows
manifests/sha256-<hex>.json  # desired mapping retained with the release
active                     # active digest
last-good                  # previous active digest
staged                     # provisional digest; empty after commit
current                    # POSIX relative symlink / Windows digest pointer file
inventory.json
generation                 # persistent generation high-water mark
pending.json               # provisional transaction, present until commit/undo
journal.jsonl              # one committed record per apply or rollback
backups/<transaction-id>/  # before-state file bytes, separate from journal
recovered.json             # idempotent recovery marker
apply.lock                 # flock on POSIX; O_EXCL/PID lock on Windows
apply.claim                # Windows acquisition/stale-reclamation advisory guard
```

The journal append is the single commit point. A transaction runs its operations,
moves the `current` pointer, and then appends its record to the journal. A failure
before the append undoes the operations. Once the record is in the journal, nothing
is undone: if the process dies before `pending.json` is removed, the next run
settles it by dropping a pending file whose id is already journaled. A recover
transaction carries a `recovers` marker naming the transaction it reversed. If an
error follows the journal publication, the apply re-raises it but the commit stays
visible: the record is in the journal and the next run settles the pending file.
The receiver keeps `pending.json` after the journal rename is visible until the state
directory has been synced to disk, so a failed directory sync leaves the pending file
in place and a later run settles it once durability is confirmed. Settling syncs the
state directory first and keeps the pending file when that sync fails.
A visible journal record is committed and recover never undoes it: when recover finds a
pending file whose id is already journaled and settling it fails, recover aborts with an
error, keeps `pending.json` and leaves the files untouched, and the next run retries the
settle.

Maintenance of the state directory (release garbage collection, backup pruning, stale
release recovery, the `current` pointer replace and unlink, settling, and status candidate
scanning) works through directory file descriptors opened without following symlinks. It
enumerates, deletes and renames relative to those descriptors and syncs the directory
descriptor, so a swapped ancestor can never redirect an operation outside the state
directory. Status reads candidate files through the same walker, with a regular-file open
and a bounded prefix read.

Journal validation requires every recorded operation path to be absolute and normalized;
a relative or unnormalized path makes the journal invalid. Execution uses only the
normalized paths.

Each record also stores `identity`, the SHA-256 of the canonical digest plus managed
set, and `before_identity` for the state it replaced. Manifests are keyed by that
identity (`manifests/<identity>.json`), so two managed sets that share one tar
digest, for example a change of harness set only, never share a manifest. The
signed managed set includes the harness list (`managed.harnesses`).

Each record identifies generation, digest and ordered operations (`write`,
`merge`, `delete`, `symlink`, `rmdir` or `mkdir`), their paths, before-state and expected after-state.
`rmdir` removes a directory under an exclusive root that is empty after the
file prune (deepest first, never the root itself, never through a symlink). Its
before-state is `{"kind": "dir", "mode": <int>}` and its after-state is missing.
`mkdir` appears only in recover and rollback records: it recreates such a directory
with the recorded `mode` (before missing, after `{"kind": "dir", "mode": <int>}`).
Undo and recover replay the operations in reverse order, so directories are
recreated shallowest first, before the files inside them. The `dir` kind is valid
only on `rmdir` and `mkdir` operations. Records written before these actions existed
carry no directory operations and stay valid unchanged.
Before-state captures modes, link destinations or a private backup path. Missing
files are recorded explicitly. Commit atomically replaces the journal with the
previous records and the new record, so an interrupted commit leaves a complete
journal. All snapshots and a provisional record are durable
before extraction, staging, target mutations or pointer changes. Reserving the
generation precedes target writes. A failed/interrupted transaction may therefore
consume a generation, which is intentionally never reused.

POSIX uses nonblocking `flock`; Windows uses an exclusive lockfile. Stale Windows
locks are reclaimed only for a demonstrably dead PID, while a separate OS advisory
guard serializes stale checks and acquisition. Malformed/unverifiable locks fail
closed. Pointer replacement is an atomic symlink rename on POSIX or atomic digest
file replacement on Windows. The tests inject both pointer/lock modes on POSIX and run
the Windows path rules through injectable `windows=` flags; the Windows CI job runs the
same suite natively. Behaviour that needs a real Windows laptop is listed under
"Windows hosts" below.

After commit the receiver keeps the active, last-good and staged releases and
manifests, plus every release and manifest referenced by a retained or pending
transaction, so rollback to a retained transaction stays possible. A repair that
re-applies the same digest does not move `last-good`. A cached release is verified
against its digest and repaired from the bundle when it is damaged. A special file
(FIFO, device, socket) inside the cache counts as damage and is never opened in
blocking mode. A repaired cache is built beside the old one and swapped in with an
atomic directory exchange (`renameat2` with `RENAME_EXCHANGE`), so active links never
dangle. There is no non-atomic fallback: clients must be Linux with `renameat2`. When
the exchange is unsupported (`ENOSYS`, `EINVAL` or `EOPNOTSUPP`) or fails for any other
reason, the repair is refused, the old release stays intact and an error is reported.
A parked release left by an older receiver is restored by the next run. Releases that a retained pointer
(`active`, `last-good`, `staged`) or a retained transaction can still restore are
pinned against garbage collection, and a legacy manifest keyed by the release name
is kept while its release lives and is used as a rollback fallback.

Backups: every apply snapshots the actual pre-state of each touched path, including
paths that drifted from the last applied state. After each commit the receiver keeps
the `backups/<tx>` directories of the last N committed transactions (default 5, set
`KSTACK_BACKUP_KEEP` in `$XDG_CONFIG_HOME/kstack/env`, default `$HOME/.config/kstack/env`; values below 1 count as 1) plus
the one referenced by `pending.json`, and removes the rest, including orphans of
failed transactions. `last-good` keeps its meaning of the previous active digest, so
two bad applies in a row leave `last-good` pointing at a bad release. The retained
transaction backups are the deeper fallback.

List the retained transactions locally and offline with
`python -m kstack_apply.backups` (run from the scripts directory or with it on
`PYTHONPATH`). It takes no arguments or remote input and prints JSON with, newest
first, each transaction's id, op, generation, digest, time and paths. Do not add
argument parsing to `kstack_apply.__main__`: arguments there are ignored, including
from SSH forced commands.
 Automatic
failure undo restores before-state; a process death leaves pending recovery.
All recovery paths and backups are preflighted before restoration, including
checking for changed or symlinked ancestors.

Target access is no-follow. On POSIX every read, snapshot, write, delete, symlink
creation and restore walks the path one component at a time from the filesystem
root with `O_NOFOLLOW` directory descriptors and then acts relative to the final
parent descriptor. The separate ancestor check is therefore not the only guard: a
directory that is swapped for a symlink after validation fails closed with a
protocol error and nothing is read or written outside the tree. The same holds
for the read-only paths: exclusive directory scans, plan and status reads,
drift and release tree signatures, state reads (journal, pointers, generation,
JSON files) and recovery backup reads all go through one shared descriptor
walker (`safefs`). Directory scans descend through no-follow descriptors, so a
swapped ancestor is reported as drift or refused, never followed. Windows keeps
path-based operations.

Once a journaled pending record has been settled successfully, recovery ends
there: the transaction is committed, so a retry after an earlier failed settle
never reverses it and the installed files and the active pointer stay as the
committed apply left them. Garbage collection of the manifests directory removes
plain files only, one unlink through the parent descriptor. A directory found at
a manifest path is foreign: it is left alone and its path is reported as
`unexpected_manifest_dirs` in the recover result. Recursive deletion applies
only to the release and backup trees.

## Windows hosts

Phase 6b. Python stdlib only, same protocol, different filesystem and process rules.

Install with `scripts/install-kstack-receiver.ps1` (PowerShell 5.1, `-WhatIf` supported,
idempotent). It copies the receiver to `%LOCALAPPDATA%\kstack\receiver\<version>`, writes
a stable launcher `%LOCALAPPDATA%\kstack\receiver\kstack-apply.cmd`, writes the
allowed-signers file (principal `kstack-hub`) from the hub public key, and prints the
`authorized_keys` line. The launcher sets `HOME` from `%USERPROFILE%` when it is unset
(the receiver requires an explicit absolute `HOME`), sets `KSTACK_APPLY_ALLOWED_SIGNERS`
and `KSTACK_HOST_ID` unless the process environment already defines them (process
environment wins over the env file), and runs a real Python found with `py -3`
or an absolute `python.exe`. The Microsoft Store stub under
`%LOCALAPPDATA%\Microsoft\WindowsApps` is rejected because it only opens the Store.

Remote command and keys. The Windows OpenSSH default shell is `cmd.exe`, so the hub
sends no remote command and the forced command does the work:

    command="C:\Users\example\AppData\Local\kstack\receiver\kstack-apply.cmd",restrict ssh-ed25519 AAAA... kstack-hub

`restrict` disables pty, forwarding and agent use. For an account in the Administrators
group, sshd reads `C:\ProgramData\ssh\administrators_authorized_keys`; its ACL must
grant only SYSTEM and Administrators (sshd ignores it otherwise). That holds unless
`sshd_config` changed the `Match Group administrators` block. For a standard account use
`%USERPROFILE%\.ssh\authorized_keys` instead. The installer prints which file applies
but never edits either, because that is a privilege decision for the operator.

Differences from POSIX:

- No symlinks. The stable launcher plus the `current` digest pointer file (replaced with
  `os.replace`) stand in for them. A bundle with symlink or hard link tar members is
  refused on Windows, which also means no reparse points are ever created.
- Tar member names and managed targets are checked with Windows semantics in addition to
  the POSIX rules: no backslash, drive letter (`C:`, `C:x`), `\\?\` or UNC prefix,
  alternate data stream (`name:stream`), device names (CON, PRN, AUX, NUL, CONIN$,
  CONOUT$, COM1-9, LPT1-9, with or without an extension) and no component ending in a
  dot or space. Spaces inside a name and Unicode are fine.
- `os.replace`, unlink, rmdir and rmtree retry on winerror 5, 32 and 33 (access denied,
  sharing violation, lock violation) with bounded backoff (about 1.5 s in total), so a
  virus scanner or indexer holding a file briefly does not fail the apply. A file that
  stays locked fails the transaction before the journal commit and the normal rollback
  runs.
- `ssh-keygen` is `%SystemRoot%\System32\OpenSSH\ssh-keygen.exe`, never found through
  `PATH`. A missing binary is a clean protocol error.
- Descriptor-based no-follow walking (`safefs`) is POSIX only; Windows uses path-based
  operations with the checks above.
- The repair path `replace_release` needs Linux `renameat2(RENAME_EXCHANGE)` and is
  refused on Windows with a clear error. Normal apply, recover and rollback do not use it.
- Hook commands render as PowerShell `-EncodedCommand` (UTF-16LE base64). The hub renders
  `$HOME/...` tokens with the host's `home` and backslash separators when the inventory
  entry has `"os": "windows"`.

Hub side. The inventory entry takes an optional `os` key, `"posix"` (default) or
`"windows"`. A windows `home` must be drive-qualified and absolute (`C:\Users\example`);
UNC, `\\?\`, drive-relative and `..` are rejected. Mappings in `hub/bundle.json` may carry
`"os": "posix"`; those (the bash hooks in `claude-home/hooks`) are omitted for windows
hosts because they need `/bin/bash`. Hub-rendered commands are hook entries only; the hub
renders no statusline or MCP stdio command today.

Needs a real Windows laptop to verify: sshd forced command and `restrict` end to end with
stdin binary-clean (no CRLF translation of the envelope through `cmd.exe`); the
administrators_authorized_keys ACL; the launcher under the Store-stub PATH; a Windows
Defender or indexer lock hitting the retry path; a hub-rendered hook running
under PowerShell; Developer Mode off and non-admin account behaviour; long paths over
260 characters; case-insensitive name collisions between two targets.

## Operations

- **apply**: authenticated install; generation must exceed the local high-water
  mark. Merge managed hooks, write desired files/links and prune the old inventory.
- **status**: authenticated, read-only; reports the local active digest, the `generation` high-water mark
  and `committed_generation` (the last journaled transaction) together with
  `committed_identity` (the SHA-256 of the canonical digest plus managed set) and `committed_digest`, all read from the journal tail only, so status and recover
  report the same committed state even after a recover. The `current` pointer is reported apart as `active_pointer_digest`, and `publication_pending` is true when a pending file exists or the pointer disagrees with the journal; preflight paths, subscription and candidates without creating state. It also
  reports a bounded `drift` list: owned files whose content differs from the last
  applied state, and files present in exclusive directories that the bundle does
  not define. Paths only, never contents. Comparisons, including the scan of exclusive
  directories, stream entry by entry with one shared file-count and byte budget and
  stop as soon as it runs out, without sorting whole directories; when the budget runs out the report sets
  `incomplete`. A missing active release or manifest is reported as unhealthy
  drift rather than skipped. Symlinked archive sources are compared by the regular file they resolve to
  inside the release, so a valid archive link reports drift only when the target
  differs. The hub uses only the `committed_*` fields: it compares the committed digest, `committed_identity` and
  `committed_generation` (the bundle summary exposes the same `identity`), treats a host reporting drift as not in sync, and
  re-applies the same digest with a higher generation; the hub stores the reserved target identity with its reservation and, after a restart, records a reserved target as applied only when generation, digest and identity all match the committed state. The drift paths
  are recorded in the store status and cycle log. Drift paths are kept when a repair is
  rejected or unknown.
- **apply and rollback responses**: `committed_generation` and `committed_identity`
  come from the transaction that was just committed, never from the one it replaced,
  so the response digest, identity and generation describe one state.
- **rollback**: authenticated **new, higher generation**. Send the original tar
  and managed set for a release still retained locally. A missing release or
  differing manifest is rejected. Restore the transaction before-state, including
  local file edits made before the rolled-back apply. Hook settings edited since
  that apply are re-merged into the current config, preserving live unmanaged
  hooks. Targets edited since the apply do not block the rollback: the rollback
  transaction snapshots their current state first, so nothing is lost. Rolling back
  into an exclusive root also deletes the extra files currently present in it,
  each with a backup, but only under the exact policy of the target transaction:
  the exclusive roots are revalidated, every delete is revalidated, and files that
  existed before that apply (captured as `exclusive_before` in its record) are
  spared. A root whose pre-apply scan failed records no list and nothing is deleted
  there. Missing backup bytes are an `invalid_request` and change nothing. Rollback
  itself is journaled.
- **recover**: local unsigned envelope (zero-length signature is allowed), usually
  with an empty archive, its SHA-256 and empty managed set. Refused whenever
  `SSH_CONNECTION` or `SSH_ORIGINAL_COMMAND` is present, even if empty. Undo the
  pending transaction with the original conflict checks (changed or symlinked
  ancestors, targets matching no journaled state fail closed). Otherwise restore
  the last committed transaction's before-state as a new journaled transaction:
  the current state, including local edits, is snapshotted first and then restored,
  so nothing is lost and later edits do not block the restore. The recover
  transaction does not raise the generation high-water mark, and `recovered.json`
  points at it, so repeating recovery is idempotent. First-apply recovery removes
  the managed additions and clears current. No CLI flag bypasses the stdin-only
  contract.

Successful mutations and status emit exactly one JSON object and exit 0. Failure
emits one object and exits nonzero:

```json
{"ok":false,"op":"apply","host":"main-host","generation":0,"digest":null,"applied":{"written":[],"merged":[],"pruned":[]},"candidates":[],"preflight":{},"error":{"code":"invalid_request","message":"host mismatch"}}
```

`preflight` includes OS, Python version, injected home, paths and existence flags
for all harnesses, and `features` (see Capability gating). `subscription` appears when configured. Applied lists describe
paths or harness/event identities, never file contents, keys or signature output.
Stable error codes include `invalid_request`, `unsafe_tar`, and `locked`.

## Plugins and authoritative hooks (phase 7)

The hub owns the plugin set 1:1. The desired state is `plugins/manifest.json`
(captured from a reference host by `scripts/plugins-capture.py`; public ids, GitHub
repos, versions and SHAs only, never an install path).

- **`managed.plugins`** is `{"manifest": {...}, "execute": bool}`, inside the signed
  managed set, so a manifest change or a flag flip changes the identity and needs a new
  generation. `manifest` holds only `version` (1) and the sections `claude`, `codex`,
  `npm` that the profile's harnesses select. Every plugin must name a marketplace
  listed for its harness (`openai-curated` is implicit for codex). Unknown keys, ids,
  repos, versions and SHAs that fail the validators are rejected before any write.
  Claude plugin versions are semver or a 7-40 hex commit prefix; the latter has no
  ordering, so any difference from the manifest means update.
- **Unmanaged marketplaces (exceptions)**: a codex marketplace entry `{"unmanaged": true}`
  (no other key) tells the receiver to leave that marketplace and every plugin from it
  alone on the host: no marketplace add or remove, no plugin install, uninstall or
  remove, no drift. The manifest may not declare a plugin from an unmanaged
  marketplace. The exception list itself is hub-defined, so the 1:1 rule still holds
  for everything else. Use it for vendor-bundled sets such as Codex's
  `openai-bundled` and `openai-primary-runtime`. A receiver older than this rule
  rejects the key, so upgrade receivers before the hub ships a manifest that uses it.
  Claude rejects it: `enabledPlugins` and `extraKnownMarketplaces` are replaced 1:1
  with the flag on, so a Claude exception could not be honoured.
- **`execute`** mirrors the subscription flag `plugins`. With `false` the receiver
  only reports: no CLI runs, and the hub does not send any settings key
  (`hooks`, `enabledPlugins`, `extraKnownMarketplaces`) and does not make `.claude/hooks`
  exclusive. This is ONE flag for both plugins and hooks: with it off hooks stay an
  additive merge and extra hook files on the host are kept (rules stay exclusive).
  Plugin drift is attached to the host
  as `plugins_drift` and the host stays in sync (no new generation, no push).
- **Settings `keys` mode**: `managed.settings.<harness> = {"mode":"keys","keys":{...}}`.
  The listed top-level keys of `settings.json` (`hooks`, `enabledPlugins`,
  `extraKnownMarketplaces`) are replaced, not merged; every other key survives.
  Registry hook merging runs after the replacement, so hooks-sync entries stay.
  `.claude/hooks` is an `exclusive` mapping, but only with the flag on: the hub drops it
  from the exclusive set otherwise. The `hidden` mapping flag lets a bundle
  carry the dotfile `.rtk-hook.sha256`, a static digest of the rtk hook.
- **`plan` op**: authenticated like `status`, read-only, no state or generation change.
  Returns `plan.settings` (keys to replace, hook commands that would be removed),
  `plan.files` (written, merged, pruned) and `plan.plugins` (`execute`, the ordered
  steps with argv, `drift`, `version_ahead`). Hub side: `kstack-hub plan --host H`.
- **Executor**: runs after the file commit, under the apply lock, from live state read
  again after that commit. Order: marketplace add, install/update/enable/disable,
  uninstall, marketplace remove, npm. Argv comes only from fixed templates with
  validated ids (`shell=False`, timeouts, `uninstall` always `--keep-data`). npm uses
  exact pins under `%APPDATA%\npm` on Windows and `~/.local` elsewhere, and removes
  only packages this receiver installed (tracked in its state file). A rollback runs
  the executor too, converging plugins on the restored generation's manifest.
- **Drift**: a failed step, missing CLI (`cli_missing`), missing node (`node_missing`),
  or a version/SHA mismatch. A stale plugin is fixed with `claude plugin update <id> -y`
  (codex: `codex plugin add`). A live semver newer than the manifest is `version_ahead`:
  informational, never drift. Status reports `plugins_drift` and `plugins_execute`,
  computed from the committed manifest; a pending step counts as drift. With the flag
  on the hub treats a host as in sync only when files and plugins both match.
  `version_differs` (a sha-versioned plugin already converged as `latest`) is info-only: it
  is listed in `plan.info` and `plugins_drift` but never blocks sync. The kinds that block are
  `cli_missing`, `node_missing`, `step_failed` and a pending step.
- **Time budget**: one plugin run is bounded by `KSTACK_APPLY_PLUGIN_BUDGET` (default 600 s,
  1..7200). Each step gets at most `KSTACK_APPLY_PLUGIN_TIMEOUT` (default 300 s) and at most the
  time left; once the budget is spent the remaining steps are not run and are reported as
  `step_failed`, so they stay blocking drift. The hub sends a push that carries plugin steps with
  `--plugins-timeout` (env `KSTACK_HUB_PLUGINS_TIMEOUT`, default 900 s, must be positive) instead
  of the 120 s SSH default; keep it above the receiver budget. A timed-out push is resolved by a
  status probe, and committed files with blocking plugin drift are `plugins_failed`, never `applied`.
- **Node location**: an absolute `KSTACK_NODE_DIR` (process env or the kstack env file;
  a relative value is ignored) is put first on the PATH of the plugin steps and of the `npm`
  and `node` lookups. Use it when the `npm` on PATH is a shim that the sshd session cannot
  run, e.g. on Windows a version-manager shim behind a user-created junction fails with
  Windows error 448 (untrusted mount point).
- **`converge` op**: a signed bundle with the same digest and managed set as the last apply,
  `op: "converge"`. The receiver re-runs only the plugin steps of the already committed manifest:
  it requires `generation` to equal the current high-water mark and the committed generation,
  the committed digest to equal the header digest and the active pointer, and the committed
  identity to equal the identity of that digest and managed set. It writes no journal, backups
  or files and does not raise the generation. An older receiver rejects the unknown op.
- **`plugins_attempt`**: after a plugin run with blocking drift the receiver records the
  identity and the failed `(harness, kind, target)` steps in `plugins-attempt.json` (removed
  when a run ends clean). `status` returns `plugins_attempt = {identity, failed, age}` (`age` in
  seconds, measured on the receiver) only when that identity is the committed one. The hub
  does not push again while the same steps failed for the same identity and `age` is under
  `--plugins-backoff` (env `KSTACK_HUB_PLUGINS_BACKOFF`, default 21600 s, 0 = always retry,
  negative rejected); it reports `plugins_failed` without a push. After the backoff it sends a
  `converge` push. A changed bundle digest goes through the normal apply with a new generation.
- **Host opt-in**: `KSTACK_PLUGINS_WRITER=hub` (process env or the kstack env file) makes
  `claude-home.py` stop merging the plugin settings keys and the `hooks` key,
  `agents-sync.sh` skip its plugin and npm writes, `hooks-sync.py` skip the Claude
  `settings.json` (codex and the other harnesses are still synced) and
  `jev/register_hooks.py` skip its Claude target. `agents-sync.sh` reads the optimaizr pin
  from the manifest. Anything else that writes `~/.claude/settings.json` hooks (an
  installed jev-bridge, herdr-handoff `dist`, a hand edit) is outside the repo: with
  the flag on, its entries are removed unless `claude-home/settings.json` or
  `hooks/registry.json` ships them. A test pins the bundle as a superset of the known
  live commands.

- **Instruction files** (Phase 2b-1, no protocol change): the hub bundle carries the
  rulesync-rendered `.claude/CLAUDE.md`, `.codex/AGENTS.md` and `.pi/agent/AGENTS.md` as plain
  `file` mappings per subscribed harness; a v1 receiver applies them unchanged. Host opt-in
  `KSTACK_HUB_OWNS_INSTRUCTIONS=1` makes `agents-sync.sh` / `agents-check.sh` skip their three
  rules steps. MCP config is the next bullet (Phase 2b-2).

- **MCP server config** (Phase 2b-2, `managed.mcp`, capability `mcp-v1`): see the section below.
  Host opt-in `KSTACK_HUB_OWNS_MCP=1` makes `agents-sync.sh` / `agents-check.sh` skip their local
  MCP generation.

Never touched: plugin option values, plugin data directories, auth files, `.claude.json`.

## MCP server config (Phase 2b-2)

`managed.mcp` is an optional object `{harness: [item, ...]}` with the harnesses `claude`, `codex`,
`opencode` and `agy`. It is a managed block next to `files`, `entries` and `settings`, not a file mapping.

**Targets are fixed in the receiver** and cannot be chosen by a bundle:

| harness | file | owned part | format |
|---|---|---|---|
| claude | `~/.claude.json` | `mcpServers` members | JSON |
| codex | `~/.codex/config.toml` | `[mcp_servers.<name>]` tables | TOML |
| opencode | `$XDG_CONFIG_HOME/opencode/opencode.jsonc` | `mcp` members | JSONC |
| agy | `~/.gemini/config/mcp_config.json` | `mcpServers` members | JSON |

`.claude.json` stays a protected path for `files` and exclusive mappings, and file mappings onto the
codex and agy config files are refused too: only `managed.mcp` writes these.

**Item**: `{"name", "spec", "requires": [...], "optional": [...], "https_only": [...]}`; only `name` and
`spec` are required. `name` matches `^[A-Za-z0-9_-]{1,64}$` and is unique per harness. Spec values are
strings, booleans, integers, lists of strings or objects of strings (no floats, no null).

- `${VAR}` may appear only inside string values, and `VAR` must be on the receiver's allowlist:
  `KSTACK_SPLICEDOCK_MCP_URL`, `KSTACK_SPLICEDOCK_AGY_URL`, `KSTACK_HERDR_MCP_JS`, `KSTACK_HERDR_HC`,
  `KSTACK_HERDR_APP`, `KSTACK_NODE` (default `node`) and `HOME`. The receiver resolves them from its
  own environment (and `kstack.env`) at apply time, so hostnames and paths never travel in the bundle.
- `requires`: when one of these variables is unset the whole server is omitted on that host.
- `optional`: dotted paths (one or two segments, for example `env.HERDR_MCP_HC`) dropped when a variable
  they reference is unset.
- `https_only`: top-level keys dropped when the resolved `spec.url` is not `https://`.
- Any other unset variable rejects the plan.

**Ownership.** The receiver edits only the members it owns, tracked in the inventory. A desired server
whose name already exists in the file is adopted: its entry is replaced by the hub's resolved spec and
becomes owned. A server that leaves the bundle (or whose harness is dropped from `managed.mcp`) is removed;
members the hub never desired are never touched. The editors are lossless: BOM, CRLF, comments, key order
and unrelated content are preserved, files are replaced atomically with their mode kept, with a backup
and an optimistic re-hash before the swap (one re-merge if the file changed underneath, then the apply
fails). A malformed file, a symlinked config or ancestor, a non-UTF-8 or oversized file, and a TOML file
with duplicate, inline or dotted `mcp_servers` definitions fail the plan before any write. Rollback and
recover restore only the owned names, so concurrent edits to other members survive; recovering a first-ever
apply deletes a created TOML file and leaves an empty container in a created JSON file.

**Drift.** Status reports `mcp_changed` and `mcp_missing` (`harness:name`), re-resolving the committed raw
specs, so a host whose environment changed reports drift without any bundle change. They count as
drift for in-sync decisions like any other owned file.

**Capability.** Preflight returns `features: ["mcp-v1"]`. The hub includes `managed.mcp` in `apply`
and `converge` bundles only for a host that advertises it; for an older receiver (no `features`
key counts as none) it omits the block and records a non-fatal `receiver_upgrade_needed` note on the
host outcome, because an older receiver would reject the unknown key and refuse every push. The `status`
bundle never carries `mcp`, and one flag feeds every bundle of a reconcile so identities stay comparable.
`kstack-hub plan` has no preflight and builds its bundle without `mcp`.
The hub filters the lists to the profile's harnesses, so a host subscribed to `pi` only gets no MCP block
and no `~/.codex/config.toml` is created on a host without codex.

**Security.** A server entry is a program the agents will run (`command`, `args`) or an endpoint they will
call. A signed bundle can therefore define code that runs under the agents, with the same trust as hook
commands: the signing key is the boundary. The bundle never carries secrets: tokens are referenced by
environment variable name (`bearer_token_env_var`), helper command or file reference only.

## Fixture-only validation

From the repository root, use a Python 3.10+ interpreter with pytest:

```text
python3 -m pytest -q jev/tests scripts/tests
```

Integration fixtures generate disposable ed25519 keys and skip with a reason if
`ssh-keygen` is unavailable. Never run this receiver against a live home to test
it, and never run any npm sync script as part of receiver validation.

## Operator decisions

- D1: Files written at runtime are never hub-owned. For example, the project trust that codex writes to its config.toml belongs to the tool, not to the hub.
- D2: A hub reconcile overrides a local `recover` on the next cycle. This is by design.
- D3: Splicedock owns `~/.claude/skills`. The hub never touches it. Manifest and bundle validation refuse any target equal to `.claude/skills` or inside it, in every mode, and refuse `.claude` itself as an exclusive target, on both the hub side and the kstack-apply side. A legacy inventory entry under `.claude/skills` is ignored: it is never pruned and never fatal.

## Behaviours closed in round six

- Settle opens the state directory once with `O_DIRECTORY|O_NOFOLLOW` and runs every step relative to that descriptor, so a state path swapped for a symlink mid-settle is never followed. This holds with and without the renameat2 exchange.
- `committed_generation`, `committed_identity` and `committed_digest` in status come from the last journal record, also after `recover` and `rollback`. A recover record carries the generation of the live record it restored; the generation high-water mark is not lowered.
- A bundle is rejected when a member's parent path component is a symlink member of the same archive, and when a parent component resolves through a symlink on disk under the target root.
- Drift stops reading when the aggregate byte budget is spent. A file larger than the remaining budget is skipped from its fstat size without reading. Status reports `drift_complete` and lists every path it did not examine in `drift_unchecked`, next to `incomplete`.
- An interrupt before the journal fsync completes is recovered by `recover`: if the commit record is not visible the previous release is restored, and if it is visible the apply is kept.
