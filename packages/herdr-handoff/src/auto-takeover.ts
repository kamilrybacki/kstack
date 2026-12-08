import { existsSync, readFileSync } from "node:fs";
import { resolve } from "node:path";
import { parseClaudeNativeLog } from "./adapters/claude.js";
import { parseCodexNativeLog } from "./adapters/codex.js";
import {
  discoverLatestNativeSession,
  type DiscoveryOptions,
} from "./auto-discover.js";
import { prepareProviderHandoff } from "./handoff-service.js";
import type { ThreadStoreBackend } from "./store.js";
import {
  DEFAULT_HISTORY_BUDGET,
  type ContextHandoffRecord,
  type HandoffThread,
  type HistoryBudget,
  type ProviderKind,
  type ThreadRun,
} from "./types.js";

export interface HookPayload {
  cwd?: string;
  session_id?: string;
  thread_id?: string;
  transcript_path?: string;
  prompt?: string;
}

export interface PromptHookResult {
  threadId: string;
  injected: boolean;
  handoff: ContextHandoffRecord | null;
  additionalContext: string | null;
  syncedOtherRuns: number;
  reconciledCount: number;
}

export interface StopHookResult {
  threadId: string | null;
  syncedRuns: number;
  confirmedHandoffs: number;
}

export interface AutoTakeoverOptions {
  discovery?: DiscoveryOptions;
  budget?: HistoryBudget;
  /** Optional explicit thread ID override (e.g. from HERDR_HANDOFF_THREAD_ID). */
  threadIdOverride?: string;
}

function otherProvider(p: ProviderKind): ProviderKind {
  return p === "claude" ? "codex" : "claude";
}

function parseLogForProvider(
  provider: ProviderKind,
  logPath: string,
  startOrdinal: number,
): ThreadRun[] {
  return provider === "claude"
    ? parseClaudeNativeLog(logPath, startOrdinal)
    : parseCodexNativeLog(logPath, startOrdinal);
}

function logContainsHandoffId(logPath: string | null, handoffId: string): boolean {
  if (!logPath || !existsSync(logPath)) return false;
  try {
    const content = readFileSync(logPath, "utf8");
    return (
      content.includes(`handoff_id="${handoffId}"`) ||
      content.includes(`handoff_id=\\"${handoffId}\\"`)
    );
  } catch {
    return false;
  }
}

export class AutoTakeoverEngine {
  constructor(
    private readonly store: ThreadStoreBackend,
    private readonly opts: AutoTakeoverOptions = {},
  ) {}

  async resolveOrCreateThread(
    cwd: string,
    provider: ProviderKind,
  ): Promise<HandoffThread> {
    const overrideId =
      this.opts.threadIdOverride ?? process.env.HERDR_HANDOFF_THREAD_ID;
    if (overrideId) {
      if (await this.store.exists(overrideId)) {
        return this.store.load(overrideId);
      }
      return this.store.create({
        id: overrideId,
        cwd,
        initialProvider: provider,
      });
    }

    const existing = await this.store.findByCwd(cwd);
    if (existing) return existing;
    return this.store.create({ cwd, initialProvider: provider });
  }

  /**
   * Automatically discover and import any new structured turns from `provider`'s
   * native JSONL log in `cwd` (idempotent; deduplicated by `run.id`).
   */
  async syncProviderFromDisk(params: {
    thread: HandoffThread;
    provider: ProviderKind;
    explicitLogPath?: string;
    explicitSessionId?: string;
  }): Promise<{ thread: HandoffThread; importedRuns: number }> {
    const discovered = discoverLatestNativeSession(
      params.provider,
      params.thread.cwd,
      this.opts.discovery,
    );
    const logPath =
      params.explicitLogPath ??
      discovered?.logPath ??
      params.thread.sessions[params.provider].nativeLogPath;

    if (!logPath || !existsSync(logPath)) {
      return { thread: params.thread, importedRuns: 0 };
    }

    const nativeSessionId =
      params.explicitSessionId ??
      discovered?.nativeSessionId ??
      params.thread.sessions[params.provider].nativeSessionId ??
      undefined;

    const startOrdinal = await this.store.getNextRunOrdinal(params.thread.id);
    const parsedRuns = parseLogForProvider(
      params.provider,
      logPath,
      startOrdinal,
    );
    if (parsedRuns.length === 0) {
      return { thread: params.thread, importedRuns: 0 };
    }

    return this.store.importRuns({
      threadId: params.thread.id,
      provider: params.provider,
      runs: parsedRuns,
      nativeSessionId,
      nativeLogPath: logPath,
    });
  }

  /**
   * Automatic `UserPromptSubmit` hook handler for Claude Code & Codex.
   * - Resolves logical thread by `cwd`
   * - Syncs any new turns from the OTHER CLI's native JSONL log (if local)
   * - Reconciles any prior pending handoff without double-injecting
   * - If the other CLI has unseen turns (`ordinal > cursor`), prepares a full
   *   or delta `<herdr_handoff_context>` and returns it for automatic injection!
   */
  async handlePromptSubmit(
    provider: ProviderKind,
    payload: HookPayload,
  ): Promise<PromptHookResult> {
    const cwd = resolve(payload.cwd ?? process.cwd());
    const nativeSessionId = payload.session_id ?? payload.thread_id ?? null;

    let thread = await this.resolveOrCreateThread(cwd, provider);

    // 1. Sync any newly completed turns from the OTHER provider's native log
    const other = otherProvider(provider);
    const syncedOther = await this.syncProviderFromDisk({
      thread,
      provider: other,
    });
    thread = syncedOther.thread;

    // 2. Reconcile any unresolved handoff for THIS provider before injecting again
    const unresolved = await this.store.getUnresolvedHandoffs(
      thread.id,
      provider,
    );
    let reconciledCount = 0;
    const currentLogPath =
      payload.transcript_path ??
      thread.sessions[provider].nativeLogPath ??
      discoverLatestNativeSession(provider, cwd, this.opts.discovery)?.logPath ??
      null;

    for (const h of unresolved) {
      const now = new Date().toISOString();
      if (logContainsHandoffId(currentLogPath, h.id)) {
        thread = await this.store.updateHandoffDelivery({
          threadId: thread.id,
          handoffId: h.id,
          status: "delivered",
          confirmedAt: now,
          advanceDeliveredUpToOrdinal: h.coveredRunOrdinals.to,
        });
        reconciledCount++;
      } else if (
        currentLogPath &&
        existsSync(currentLogPath) &&
        h.delivery.status === "pending"
      ) {
        // Log exists and does not contain the handoff marker -> safe to treat as unsent
        thread = await this.store.updateHandoffDelivery({
          threadId: thread.id,
          handoffId: h.id,
          status: "unsent",
        });
        reconciledCount++;
      } else {
        // Uncertain: do NOT double-inject!
        await this.store.updateHandoffDelivery({
          threadId: thread.id,
          handoffId: h.id,
          status: "uncertain",
        });
        return {
          threadId: thread.id,
          injected: false,
          handoff: null,
          additionalContext: null,
          syncedOtherRuns: syncedOther.importedRuns,
          reconciledCount,
        };
      }
    }

    // 3. Determine whether THIS provider has unseen turns from the OTHER provider
    const session = thread.sessions[provider];
    const isBrandNewNativeSession =
      nativeSessionId !== null &&
      session.nativeSessionId !== null &&
      session.nativeSessionId !== nativeSessionId;

    const cursor = isBrandNewNativeSession
      ? 0
      : Math.max(session.deliveredUpToOrdinal, session.lastCompletedRunOrdinal);

    const needsFullContext =
      isBrandNewNativeSession || session.nativeSessionId === null || cursor === 0;

    const rawDelta = await this.store.getDeltaRuns(
      thread.id,
      needsFullContext ? 0 : cursor,
    );

    // Only trigger automatic takeover if there is at least one unseen run from another provider
    const hasCrossProviderWork = rawDelta.some((r) => r.provider !== provider);
    if (!hasCrossProviderWork) {
      return {
        threadId: thread.id,
        injected: false,
        handoff: null,
        additionalContext: null,
        syncedOtherRuns: syncedOther.importedRuns,
        reconciledCount,
      };
    }

    const nextOrdinal = await this.store.getNextRunOrdinal(thread.id);
    const effectiveSession = isBrandNewNativeSession
      ? { ...session, nativeSessionId: null, deliveredUpToOrdinal: 0, lastCompletedRunOrdinal: 0 }
      : session;

    const handoff = prepareProviderHandoff({
      thread: {
        ...thread,
        sessions: {
          ...thread.sessions,
          [provider]: effectiveSession,
        },
        runs: rawDelta,
      },
      toProvider: provider,
      targetRunOrdinal: nextOrdinal,
      budget: this.opts.budget ?? DEFAULT_HISTORY_BUDGET,
    });

    if (!handoff) {
      return {
        threadId: thread.id,
        injected: false,
        handoff: null,
        additionalContext: null,
        syncedOtherRuns: syncedOther.importedRuns,
        reconciledCount,
      };
    }

    const now = new Date().toISOString();
    handoff.delivery = {
      status: "pending",
      nativeSessionId: nativeSessionId ?? session.nativeSessionId,
      attemptCount: 1,
      updatedAt: now,
    };

    await this.store.recordPendingHandoff(thread.id, handoff);

    return {
      threadId: thread.id,
      injected: true,
      handoff,
      additionalContext: handoff.renderedContext,
      syncedOtherRuns: syncedOther.importedRuns,
      reconciledCount,
    };
  }

  /**
   * Automatic `Stop` hook handler for Claude Code & Codex.
   * - Imports the just-completed turn(s) into the shared Postgres/SQLite store
   *   (making them immediately visible to the other CLI / laptop!).
   * - Confirms any `pending` handoff as `delivered` and advances `deliveredUpToOrdinal`
   *   ONLY now that the turn actually completed!
   */
  async handleStop(
    provider: ProviderKind,
    payload: HookPayload,
  ): Promise<StopHookResult> {
    const cwd = resolve(payload.cwd ?? process.cwd());
    const nativeSessionId = payload.session_id ?? payload.thread_id ?? undefined;

    const existing = this.opts.threadIdOverride
      ? (await this.store.exists(this.opts.threadIdOverride))
        ? await this.store.load(this.opts.threadIdOverride)
        : null
      : await this.store.findByCwd(cwd);

    // Lazily create thread on Stop too, so the very first interactive session in a repo is captured!
    let thread =
      existing ??
      (await this.store.create({
        id: this.opts.threadIdOverride,
        cwd,
        initialProvider: provider,
      }));

    const synced = await this.syncProviderFromDisk({
      thread,
      provider,
      explicitLogPath: payload.transcript_path,
      explicitSessionId: nativeSessionId,
    });
    thread = synced.thread;

    const unresolved = await this.store.getUnresolvedHandoffs(
      thread.id,
      provider,
    );
    let confirmedHandoffs = 0;
    const now = new Date().toISOString();

    for (const h of unresolved) {
      if (h.delivery.status === "pending") {
        await this.store.updateHandoffDelivery({
          threadId: thread.id,
          handoffId: h.id,
          status: "delivered",
          confirmedAt: now,
          advanceDeliveredUpToOrdinal: h.coveredRunOrdinals.to,
        });
        confirmedHandoffs++;
      }
    }

    return {
      threadId: thread.id,
      syncedRuns: synced.importedRuns,
      confirmedHandoffs,
    };
  }
}

/**
 * Generate the exact Claude Code (`~/.claude/settings.json`) and Codex (`~/.codex/hooks.json`)
 * hook snippets for automatic takeover.
 */
export function buildHookSnippets(cliEntrypoint: string): {
  claude: Record<string, unknown>;
  codex: Record<string, unknown>;
} {
  return {
    claude: {
      UserPromptSubmit: [
        {
          hooks: [
            {
              type: "command",
              command: `node ${cliEntrypoint} hook --provider claude --event prompt`,
              timeout: 5,
            },
          ],
        },
      ],
      Stop: [
        {
          hooks: [
            {
              type: "command",
              command: `node ${cliEntrypoint} hook --provider claude --event stop`,
              timeout: 5,
            },
          ],
        },
      ],
    },
    codex: {
      UserPromptSubmit: [
        {
          hooks: [
            {
              type: "command",
              command: `node ${cliEntrypoint} hook --provider codex --event prompt`,
              timeout: 5000,
            },
          ],
        },
      ],
      Stop: [
        {
          hooks: [
            {
              type: "command",
              command: `node ${cliEntrypoint} hook --provider codex --event stop`,
              timeout: 5000,
            },
          ],
        },
      ],
    },
  };
}
