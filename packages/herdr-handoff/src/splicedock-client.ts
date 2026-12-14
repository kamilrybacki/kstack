import { execFileSync } from "node:child_process";
import {
  existsSync,
  mkdirSync,
  readFileSync,
  renameSync,
  writeFileSync,
} from "node:fs";
import { homedir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { parseClaudeNativeLog } from "./adapters/claude.js";
import { parseCodexNativeLog } from "./adapters/codex.js";
import {
  discoverLatestNativeSession,
  discoverOtherNativeSessions,
  type DiscoveryOptions,
} from "./auto-discover.js";
import type { HookPayload } from "./auto-takeover.js";
import { resolveHcBin } from "./hc-bridge.js";
import { type KstackConfigSource, requireKstackValue } from "./kstack-config.js";
import { defaultStateDir } from "./store.js";
import type { ProviderKind, ThreadRun } from "./types.js";

export function resolveSplicedockToken(): string | null {
  if (process.env.SPLICEDOCK_MCP_TOKEN?.trim()) {
    return process.env.SPLICEDOCK_MCP_TOKEN.trim();
  }
  const xdg = process.env.XDG_CONFIG_HOME || join(homedir(), ".config");
  const tokenPath = join(xdg, "splicedock", "token");
  if (existsSync(tokenPath)) {
    try {
      const val = readFileSync(tokenPath, "utf8").trim();
      return val || null;
    } catch {
      return null;
    }
  }
  return null;
}

/**
 * Splicedock MCP endpoint. HERDR_HANDOFF_SPLICEDOCK_URL or SPLICEDOCK_MCP_URL (full URLs)
 * win; otherwise KSTACK_SPLICEDOCK_URL (base URL, no query) plus `?profile=workspace`.
 */
export function resolveSplicedockUrl(src: KstackConfigSource = {}): string {
  const env = src.env ?? process.env;
  const override = env.HERDR_HANDOFF_SPLICEDOCK_URL || env.SPLICEDOCK_MCP_URL;
  if (override) return override;
  return `${requireKstackValue("KSTACK_SPLICEDOCK_URL", src)}?profile=workspace`;
}

interface SyncedCache {
  /** Set of native run IDs already pushed to Splicedock to prevent duplicate record_turn calls. */
  syncedRunIds: string[];
}

function loadSyncedCache(cachePath: string): Set<string> {
  if (!existsSync(cachePath)) return new Set();
  try {
    const parsed = JSON.parse(readFileSync(cachePath, "utf8")) as SyncedCache;
    return new Set(Array.isArray(parsed.syncedRunIds) ? parsed.syncedRunIds : []);
  } catch {
    return new Set();
  }
}

function saveSyncedCache(cachePath: string, ids: Set<string>): void {
  mkdirSync(dirname(cachePath), { recursive: true });
  // Keep last 5000 run IDs bounded
  const arr = Array.from(ids).slice(-5000);
  const tmp = `${cachePath}.tmp.${process.pid}`;
  writeFileSync(tmp, JSON.stringify({ syncedRunIds: arr }), "utf8");
  renameSync(tmp, cachePath);
}

function parseAgyTranscript(logPath: string): ThreadRun[] {
  const raw = readFileSync(logPath, "utf8");
  const lines = raw.split(/\r?\n/).filter((l) => l.trim().length > 0);
  const runs: ThreadRun[] = [];
  let currentRun: ThreadRun | null = null;
  let ordinal = 1;

  for (const line of lines) {
    let rec: Record<string, unknown>;
    try {
      rec = JSON.parse(line) as Record<string, unknown>;
    } catch {
      continue;
    }

    const type = rec.type;
    const stepIdx = typeof rec.step_index === "number" ? rec.step_index : runs.length;
    const ts =
      typeof rec.created_at === "string"
        ? rec.created_at
        : new Date().toISOString();

    if (type === "USER_INPUT" && typeof rec.content === "string") {
      const prompt = rec.content.trim();
      if (!prompt) continue;
      currentRun = {
        id: `agy_step_${stepIdx}`,
        ordinal: ordinal++,
        provider: "agy",
        nativeSessionId: null,
        status: "completed",
        prompt,
        items: [
          {
            id: `agy_user_${stepIdx}`,
            runOrdinal: ordinal - 1,
            provider: "agy",
            kind: "user_message",
            role: "user",
            text: prompt,
            timestamp: ts,
          },
        ],
        startedAt: ts,
        completedAt: ts,
      };
      runs.push(currentRun);
    } else if (
      type === "PLANNER_RESPONSE" &&
      typeof rec.content === "string" &&
      rec.content.trim().length > 0 &&
      currentRun
    ) {
      currentRun.items.push({
        id: `agy_asst_${stepIdx}`,
        runOrdinal: currentRun.ordinal,
        provider: "agy",
        kind: "assistant_message",
        role: "assistant",
        text: rec.content.trim(),
        timestamp: ts,
      });
      currentRun.completedAt = ts;
    }
  }
  return runs;
}

function parseLog(provider: ProviderKind, logPath: string): ThreadRun[] {
  if (provider === "claude") return parseClaudeNativeLog(logPath, 1);
  if (provider === "codex") return parseCodexNativeLog(logPath, 1);
  if (provider === "agy") return parseAgyTranscript(logPath);
  return [];
}

/** Overall wall-clock budget for one hook invocation (harness timeout is 10 s, was 5 s). */
export const DEFAULT_HOOK_DEADLINE_MS = 3_500;
/** Max unsynced runs pushed per prompt-submit invocation; the rest stay in the log. */
export const DEFAULT_MAX_BACKLOG_PUSH = 3;
/** Budget kept free for the handoff lookup while the prompt path pushes a backlog. */
export const DEFAULT_LOOKUP_RESERVE_MS = 1_500;

/** Parse a positive-integer millisecond value, falling back when absent or invalid. */
export function parseDeadlineMs(
  value: string | boolean | undefined,
  fallback: number = DEFAULT_HOOK_DEADLINE_MS,
): number {
  if (typeof value !== "string") return fallback;
  const n = Number(value.trim());
  return Number.isFinite(n) && n > 0 ? Math.floor(n) : fallback;
}

export interface SplicedockHookClientOptions {
  url?: string;
  token?: string;
  /** Per-call timeout; each call is further capped by the remaining overall budget. */
  timeoutMs?: number;
  /** Overall wall-clock budget for the invocation (default {@link DEFAULT_HOOK_DEADLINE_MS}). */
  deadlineMs?: number;
  /** Absolute epoch-ms deadline; wins over `deadlineMs` (lets the CLI start the clock at process start). */
  deadlineAt?: number;
  maxBacklogPush?: number;
  lookupReserveMs?: number;
  stateDir?: string;
  discovery?: DiscoveryOptions;
  threadIdOverride?: string;
}

/**
 * Lightweight MCP client for Claude Code / Codex hooks (`UserPromptSubmit` + `Stop`)
 * that talks directly to Splicedock (`herdr_handoff__*`) using `~/.config/splicedock/token`.
 * No Postgres credentials needed on the workstation or laptop!
 */
export class SplicedockHookClient {
  private readonly url: string;
  private readonly token: string;
  private readonly timeoutMs: number;
  private readonly deadlineAt: number;
  private readonly maxBacklogPush: number;
  private readonly lookupReserveMs: number;
  private readonly cachePath: string;
  private readonly discovery?: DiscoveryOptions;
  private readonly threadIdOverride?: string;

  constructor(opts: SplicedockHookClientOptions = {}) {
    this.url = opts.url ?? resolveSplicedockUrl();
    const token = opts.token ?? resolveSplicedockToken();
    if (!token) {
      throw new Error(
        "No Splicedock token found (set SPLICEDOCK_MCP_TOKEN or ~/.config/splicedock/token).",
      );
    }
    this.token = token;
    this.timeoutMs = opts.timeoutMs ?? 4_000;
    this.deadlineAt =
      opts.deadlineAt ??
      Date.now() +
        (opts.deadlineMs !== undefined && opts.deadlineMs > 0
          ? opts.deadlineMs
          : parseDeadlineMs(process.env.HERDR_HANDOFF_HOOK_DEADLINE_MS));
    this.maxBacklogPush = opts.maxBacklogPush ?? DEFAULT_MAX_BACKLOG_PUSH;
    this.lookupReserveMs = opts.lookupReserveMs ?? DEFAULT_LOOKUP_RESERVE_MS;
    this.cachePath = join(
      opts.stateDir ?? defaultStateDir(),
      "splicedock-synced-runs.json",
    );
    this.discovery = opts.discovery;
    this.threadIdOverride =
      opts.threadIdOverride ?? process.env.HERDR_HANDOFF_THREAD_ID;
  }

  /** Milliseconds left in the overall invocation budget (never negative). */
  private remainingMs(): number {
    return Math.max(0, this.deadlineAt - Date.now());
  }

  async callTool<T = Record<string, unknown>>(
    name: string,
    args: Record<string, unknown>,
    opts: { reserveMs?: number } = {},
  ): Promise<T> {
    // Abort timeout = min(per-call timeout, remaining overall budget minus any reserve).
    const budget = this.remainingMs() - (opts.reserveMs ?? 0);
    if (budget <= 0) {
      throw new Error(`Splicedock hook deadline exhausted before ${name}`);
    }
    const controller = new AbortController();
    const timer = setTimeout(
      () => controller.abort(),
      Math.min(this.timeoutMs, budget),
    );
    try {
      const res = await fetch(this.url, {
        method: "POST",
        headers: {
          Authorization: `Bearer ${this.token}`,
          "Content-Type": "application/json",
          Accept: "application/json, text/event-stream",
        },
        body: JSON.stringify({
          jsonrpc: "2.0",
          id: 1,
          method: "tools/call",
          params: { name, arguments: args },
        }),
        signal: controller.signal,
      });

      const rawText = await res.text();
      if (!res.ok) {
        throw new Error(`Splicedock HTTP ${res.status}: ${rawText.slice(0, 200)}`);
      }

      // Handle either application/json or SSE (`data: {...}`)
      let jsonStr = rawText.trim();
      if (jsonStr.includes("data: ")) {
        for (const line of jsonStr.split(/\r?\n/)) {
          if (line.startsWith("data: ")) {
            jsonStr = line.slice(6).trim();
            break;
          }
        }
      }

      const envelope = JSON.parse(jsonStr) as {
        error?: { message?: string };
        result?: {
          isError?: boolean;
          content?: Array<{ type: string; text?: string }>;
        };
      };

      if (envelope.error) {
        throw new Error(envelope.error.message ?? "Splicedock RPC error");
      }
      const textBlock = envelope.result?.content?.[0]?.text ?? "{}";
      if (envelope.result?.isError) {
        throw new Error(textBlock);
      }
      return JSON.parse(textBlock) as T;
    } finally {
      clearTimeout(timer);
    }
  }

  private async pushUnsyncedRunsFromLog(params: {
    provider: ProviderKind;
    cwd: string;
    logPath: string;
    sessionId?: string;
    /** Stop after this many pushes (the rest stays unsynced for the next invocation). */
    maxRuns?: number;
    /** Budget (ms) that must stay free after each push, e.g. for the lookup that follows. */
    reserveMs?: number;
  }): Promise<{
    pushed: number;
    lastThreadId: string | null;
    lastRunOrdinal: number;
    parentTerminal: string | null;
    parentProvider: ProviderKind | null;
  }> {
    const empty = {
      pushed: 0,
      lastThreadId: null,
      lastRunOrdinal: 0,
      parentTerminal: null,
      parentProvider: null,
    };
    if (!existsSync(params.logPath)) return empty;
    const runs = parseLog(params.provider, params.logPath);
    if (runs.length === 0) return empty;

    const synced = loadSyncedCache(this.cachePath);
    const fresh = runs.filter((r) => !synced.has(r.id));
    if (fresh.length === 0) return empty;

    let pushed = 0;
    let lastThreadId: string | null = null;
    let lastRunOrdinal = 0;
    let parentTerminal: string | null = null;
    let parentProvider: ProviderKind | null = null;

    const reserveMs = params.reserveMs ?? 0;
    const limit = params.maxRuns ?? Number.POSITIVE_INFINITY;

    for (const run of fresh) {
      // Out of batch or out of budget: leave the rest unsynced for the next invocation.
      if (pushed >= limit || this.remainingMs() - reserveMs <= 0) break;
      const assistantText = run.items
        .filter((i) => i.kind === "assistant_message")
        .map((i) => i.text)
        .join("\n\n");
      const toolResults = run.items
        .filter((i) => i.kind === "tool_result" || i.kind === "command_result")
        .map((i) => ({
          ...(i.toolName ? { toolName: i.toolName } : {}),
          ...(i.command ? { command: i.command } : {}),
          ...(i.exitCode !== undefined ? { exitCode: i.exitCode } : {}),
          ...(i.isError ? { isError: true } : {}),
          text: i.text,
        }));

      let rec: {
        threadId?: string;
        runOrdinal?: number;
        parentTerminal?: string | null;
        parentProvider?: ProviderKind | null;
      };
      try {
        rec = await this.callTool<typeof rec>(
          "herdr_handoff__handoff_record_turn",
          {
            provider: params.provider,
            cwd: params.cwd,
            ...(this.threadIdOverride ? { threadId: this.threadIdOverride } : {}),
            ...(params.sessionId || run.nativeSessionId
              ? { sessionId: params.sessionId ?? run.nativeSessionId }
              : {}),
            prompt: run.prompt,
            response: assistantText,
            ...(toolResults.length > 0 ? { toolResults } : {}),
          },
          { reserveMs },
        );
      } catch (err) {
        // Nothing pushed yet: surface the failure. Otherwise keep the partial
        // progress (already persisted below) and leave the rest for next time.
        if (pushed === 0) throw err;
        break;
      }

      lastThreadId = rec.threadId ?? lastThreadId;
      lastRunOrdinal = rec.runOrdinal ?? lastRunOrdinal;
      parentTerminal = rec.parentTerminal ?? null;
      parentProvider = rec.parentProvider ?? null;
      synced.add(run.id);
      pushed++;
      // Persist after every push so a later kill/abort cannot cause duplicate pushes.
      saveSyncedCache(this.cachePath, synced);
    }

    return {
      pushed,
      lastThreadId,
      lastRunOrdinal,
      parentTerminal,
      parentProvider,
    };
  }

  /**
   * Notify a supervisor `hc` terminal when a child agent completes a turn.
   * Uses Splicedock `herdr__run` (`hc send`) so it works across hosts (laptop -> homelab host),
   * falling back to local `hc send`. Always fail-open.
   */
  async notifyParent(params: {
    parentTerminal: string;
    parentProvider: ProviderKind | null;
    childProvider: ProviderKind;
    threadId: string;
    runOrdinal: number;
    cwd: string;
  }): Promise<boolean> {
    // Guard against self-notification loops
    if (
      params.parentProvider &&
      params.parentProvider === params.childProvider
    ) {
      return false;
    }
    const note =
      `[herdr-handoff] thread=${params.threadId} provider=${params.childProvider} ` +
      `finished run #${params.runOrdinal} in ${params.cwd}. ` +
      `Delta is ready via herdr_handoff__handoff_get_prompt_context.`;

    try {
      await this.callTool("herdr__run", {
        args: ["send", params.parentTerminal, note],
      });
      return true;
    } catch {
      const remaining = this.remainingMs();
      if (remaining <= 0) return false;
      try {
        // execFileSync blocks the event loop: it must never outlive the budget.
        execFileSync(resolveHcBin(), ["send", params.parentTerminal, note], {
          stdio: "ignore",
          timeout: Math.min(3_000, remaining),
        });
        return true;
      } catch {
        return false;
      }
    }
  }

  async handlePromptSubmit(
    provider: ProviderKind,
    payload: HookPayload,
  ): Promise<{ injected: boolean; additionalContext: string | null }> {
    // Antigravity PreInvocation fires on every model call in a turn; only run on invocationNum === 0
    if (
      provider === "agy" &&
      typeof payload.invocationNum === "number" &&
      payload.invocationNum > 0
    ) {
      return { injected: false, additionalContext: null };
    }

    const cwd = resolve(
      payload.cwd ?? payload.workspacePaths?.[0] ?? process.cwd(),
    );
    const sessionId =
      payload.session_id ?? payload.thread_id ?? payload.conversationId;

    // 1. Push any unsynced local turns from OTHER CLIs in this cwd (in case a prior session crashed before Stop)
    // Bounded: at most `maxBacklogPush` runs, and only while the lookup keeps its reserve.
    // Failures here are non-fatal: the lookup below is what produces the injected context.
    let backlogLeft = this.maxBacklogPush;
    for (const disc of discoverOtherNativeSessions(
      provider,
      cwd,
      this.discovery,
    )) {
      if (backlogLeft <= 0 || this.remainingMs() <= this.lookupReserveMs) break;
      try {
        const res = await this.pushUnsyncedRunsFromLog({
          provider: disc.provider,
          cwd,
          logPath: disc.logPath,
          sessionId: disc.nativeSessionId,
          maxRuns: backlogLeft,
          reserveMs: this.lookupReserveMs,
        });
        backlogLeft -= res.pushed;
      } catch {
        break;
      }
    }

    // 2. Ask Splicedock for full or delta handoff context
    const res = await this.callTool<{
      injected?: boolean;
      additionalContext?: string | null;
    }>("herdr_handoff__handoff_get_prompt_context", {
      provider,
      cwd,
      ...(this.threadIdOverride ? { threadId: this.threadIdOverride } : {}),
      ...(sessionId ? { sessionId } : {}),
    });

    return {
      injected: Boolean(res.injected && res.additionalContext),
      additionalContext: res.additionalContext ?? null,
    };
  }

  async handleStop(
    provider: ProviderKind,
    payload: HookPayload,
  ): Promise<{ pushedRuns: number; parentNotified: boolean }> {
    const cwd = resolve(
      payload.cwd ?? payload.workspacePaths?.[0] ?? process.cwd(),
    );
    const sessionId =
      payload.session_id ?? payload.thread_id ?? payload.conversationId;
    const discovered = discoverLatestNativeSession(
      provider,
      cwd,
      this.discovery,
    );
    const logPath =
      payload.transcript_path ?? payload.transcriptPath ?? discovered?.logPath;
    if (!logPath) return { pushedRuns: 0, parentNotified: false };

    const pushed = await this.pushUnsyncedRunsFromLog({
      provider,
      cwd,
      logPath,
      sessionId: sessionId ?? discovered?.nativeSessionId,
    });

    let parentNotified = false;
    if (pushed.pushed > 0 && pushed.parentTerminal && pushed.lastThreadId) {
      parentNotified = await this.notifyParent({
        parentTerminal: pushed.parentTerminal,
        parentProvider: pushed.parentProvider,
        childProvider: provider,
        threadId: pushed.lastThreadId,
        runOrdinal: pushed.lastRunOrdinal,
        cwd,
      });
    }

    return { pushedRuns: pushed.pushed, parentNotified };
  }
}
