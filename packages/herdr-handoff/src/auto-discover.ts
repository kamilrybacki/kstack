import { existsSync, openSync, readSync, closeSync, readdirSync, statSync } from "node:fs";
import { homedir } from "node:os";
import { basename, join, resolve } from "node:path";
import { encodeClaudeProjectDir } from "./adapters/claude.js";
import type { ProviderKind } from "./types.js";

export interface DiscoveredNativeSession {
  provider: ProviderKind;
  nativeSessionId: string;
  logPath: string;
  mtimeMs: number;
}

export interface DiscoveryOptions {
  claudeHome?: string;
  codexHome?: string;
  maxCodexFilesToInspect?: number;
}

function readFirstLine(filePath: string): string | null {
  let fd: number | null = null;
  try {
    fd = openSync(filePath, "r");
    const buf = Buffer.alloc(16_384);
    const bytes = readSync(fd, buf, 0, buf.length, 0);
    if (bytes <= 0) return null;
    const text = buf.subarray(0, bytes).toString("utf8");
    const nl = text.indexOf("\n");
    return nl === -1 ? text : text.slice(0, nl);
  } catch {
    return null;
  } finally {
    if (fd !== null) {
      try {
        closeSync(fd);
      } catch {
        // ignore
      }
    }
  }
}

/**
 * Discover the most recently modified Claude Code JSONL log for `cwd`.
 */
export function discoverLatestClaudeLog(
  cwd: string,
  claudeHome: string = join(homedir(), ".claude"),
): DiscoveredNativeSession | null {
  const projectDir = join(claudeHome, "projects", encodeClaudeProjectDir(cwd));
  if (!existsSync(projectDir)) return null;

  let entries: string[];
  try {
    entries = readdirSync(projectDir).filter((f) => f.endsWith(".jsonl"));
  } catch {
    return null;
  }

  let best: DiscoveredNativeSession | null = null;
  for (const file of entries) {
    const full = join(projectDir, file);
    try {
      const st = statSync(full);
      if (!st.isFile() || st.size === 0) continue;
      if (!best || st.mtimeMs > best.mtimeMs) {
        best = {
          provider: "claude",
          nativeSessionId: basename(file, ".jsonl"),
          logPath: full,
          mtimeMs: st.mtimeMs,
        };
      }
    } catch {
      // ignore unreadable file
    }
  }
  return best;
}

/**
 * Discover the most recently modified Codex rollout JSONL log whose `session_meta.cwd` matches `cwd`.
 */
export function discoverLatestCodexLog(
  cwd: string,
  codexHome: string = join(homedir(), ".codex"),
  maxFilesToInspect: number = 40,
): DiscoveredNativeSession | null {
  const sessionsRoot = join(codexHome, "sessions");
  if (!existsSync(sessionsRoot)) return null;

  const targetCwd = resolve(cwd);
  const candidates: Array<{ path: string; mtimeMs: number }> = [];
  const stack = [sessionsRoot];

  while (stack.length > 0) {
    const dir = stack.pop()!;
    let entries: string[];
    try {
      entries = readdirSync(dir);
    } catch {
      continue;
    }
    for (const name of entries) {
      const full = join(dir, name);
      try {
        const st = statSync(full);
        if (st.isDirectory()) {
          stack.push(full);
        } else if (st.isFile() && name.endsWith(".jsonl") && st.size > 0) {
          candidates.push({ path: full, mtimeMs: st.mtimeMs });
        }
      } catch {
        // ignore
      }
    }
  }

  candidates.sort((a, b) => b.mtimeMs - a.mtimeMs);

  for (const cand of candidates.slice(0, maxFilesToInspect)) {
    const firstLine = readFirstLine(cand.path);
    if (!firstLine) continue;
    try {
      const rec = JSON.parse(firstLine) as {
        type?: string;
        payload?: { id?: string; session_id?: string; cwd?: string };
      };
      if (rec.type !== "session_meta" || !rec.payload?.cwd) continue;
      if (resolve(rec.payload.cwd) !== targetCwd) continue;
      const sessionId = rec.payload.id ?? rec.payload.session_id;
      if (!sessionId) continue;
      return {
        provider: "codex",
        nativeSessionId: sessionId,
        logPath: cand.path,
        mtimeMs: cand.mtimeMs,
      };
    } catch {
      // ignore malformed line
    }
  }
  return null;
}

export function discoverLatestNativeSession(
  provider: ProviderKind,
  cwd: string,
  opts: DiscoveryOptions = {},
): DiscoveredNativeSession | null {
  if (provider === "claude") {
    return discoverLatestClaudeLog(cwd, opts.claudeHome);
  }
  if (provider === "codex") {
    return discoverLatestCodexLog(
      cwd,
      opts.codexHome,
      opts.maxCodexFilesToInspect,
    );
  }
  return null;
}

/**
 * Providers that have built-in native JSONL session log parsers on disk.
 * Other agents (agy, pi, opencode, custom) sync directly into the shared store
 * via `record-turn` / `hook --event stop` or custom log adapters.
 */
export const DISK_DISCOVERABLE_PROVIDERS: readonly ProviderKind[] = [
  "claude",
  "codex",
];

export function discoverOtherNativeSessions(
  excludeProvider: ProviderKind,
  cwd: string,
  opts: DiscoveryOptions = {},
): DiscoveredNativeSession[] {
  const found: DiscoveredNativeSession[] = [];
  for (const p of DISK_DISCOVERABLE_PROVIDERS) {
    if (p === excludeProvider) continue;
    const hit = discoverLatestNativeSession(p, cwd, opts);
    if (hit) found.push(hit);
  }
  return found;
}
