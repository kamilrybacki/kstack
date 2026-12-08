import { randomUUID } from "node:crypto";
import {
  composeEffectivePrompt,
  prepareProviderHandoff,
} from "./handoff-service.js";
import type { ThreadStoreBackend } from "./store.js";
import {
  DEFAULT_HISTORY_BUDGET,
  getOrInitSession,
  type ContextHandoffRecord,
  type HandoffThread,
  type HistoryBudget,
  type ProviderAdapter,
  type ProviderKind,
  type StructuredItem,
  type ThreadRun,
} from "./types.js";

export class ContextHandoffDeliveryUncertainError extends Error {
  constructor(
    public readonly threadId: string,
    public readonly handoffId: string,
    public readonly toProvider: ProviderKind,
    message?: string,
  ) {
    super(
      message ??
        `Delivery of handoff ${handoffId} to ${toProvider} in thread ${threadId} is uncertain. ` +
          `Refusing blind re-injection to avoid duplicate history. ` +
          `Inspect the session or run 'herdr-handoff resolve ${threadId} ${handoffId} --as delivered|unsent'.`,
    );
    this.name = "ContextHandoffDeliveryUncertainError";
  }
}

export interface SendTurnOptions {
  threadId: string;
  provider?: ProviderKind;
  prompt: string;
  budget?: HistoryBudget;
  timeoutMs?: number;
}

export interface SendTurnResult {
  thread: HandoffThread;
  run: ThreadRun;
  handoff: ContextHandoffRecord | null;
  reconciledPreviousHandoff: ContextHandoffRecord | null;
}

export class HandoffOrchestrator {
  private readonly adapters: Map<ProviderKind, ProviderAdapter>;

  constructor(
    private readonly store: ThreadStoreBackend,
    adapters: ProviderAdapter[],
  ) {
    this.adapters = new Map(adapters.map((a) => [a.provider, a]));
  }

  private getAdapter(provider: ProviderKind): ProviderAdapter {
    const adapter = this.adapters.get(provider);
    if (!adapter) {
      throw new Error(`No adapter registered for provider: ${provider}`);
    }
    return adapter;
  }

  /**
   * Reconcile any pending/uncertain handoff targeting `toProvider` before attempting
   * a new send. Uses indexed `getUnresolvedHandoffs()` and ACID `updateHandoffDelivery()`.
   */
  private async reconcilePendingHandoffs(
    thread: HandoffThread,
    toProvider: ProviderKind,
    adapter: ProviderAdapter,
  ): Promise<{
    thread: HandoffThread;
    reconciled: ContextHandoffRecord | null;
  }> {
    const unresolved = await this.store.getUnresolvedHandoffs(
      thread.id,
      toProvider,
    );
    if (unresolved.length === 0) {
      return { thread, reconciled: null };
    }

    let currentThread = thread;
    let lastReconciled: ContextHandoffRecord | null = null;
    const session = getOrInitSession(currentThread, toProvider);

    for (const handoff of unresolved) {
      const probe = await adapter.probeDelivery({
        nativeSessionId:
          handoff.delivery.nativeSessionId ?? session.nativeSessionId,
        nativeLogPath: session.nativeLogPath,
        handoffId: handoff.id,
        cwd: currentThread.cwd,
      });

      const now = new Date().toISOString();
      if (probe === "delivered") {
        currentThread = await this.store.updateHandoffDelivery({
          threadId: currentThread.id,
          handoffId: handoff.id,
          status: "delivered",
          confirmedAt: now,
          advanceDeliveredUpToOrdinal: handoff.coveredRunOrdinals.to,
        });
        lastReconciled =
          currentThread.handoffs.find((h) => h.id === handoff.id) ?? handoff;
      } else if (probe === "not_delivered") {
        currentThread = await this.store.updateHandoffDelivery({
          threadId: currentThread.id,
          handoffId: handoff.id,
          status: "unsent",
        });
        lastReconciled =
          currentThread.handoffs.find((h) => h.id === handoff.id) ?? handoff;
      } else {
        await this.store.updateHandoffDelivery({
          threadId: currentThread.id,
          handoffId: handoff.id,
          status: "uncertain",
        });
        throw new ContextHandoffDeliveryUncertainError(
          currentThread.id,
          handoff.id,
          toProvider,
        );
      }
    }

    return { thread: currentThread, reconciled: lastReconciled };
  }

  /**
   * Execute a turn on the active or newly selected provider.
   * Uses indexed delta retrieval (`getDeltaRuns`) and ACID transactions
   * (`recordPendingTurn` before CLI invocation, `commitTurnOutcome` after).
   */
  async sendTurn(options: SendTurnOptions): Promise<SendTurnResult> {
    let thread = await this.store.load(options.threadId);
    const toProvider = options.provider ?? thread.activeProvider;
    const adapter = this.getAdapter(toProvider);

    // Step 1: Reconcile any prior pending/uncertain handoff for target provider
    const recon = await this.reconcilePendingHandoffs(
      thread,
      toProvider,
      adapter,
    );
    thread = recon.thread;
    const reconciledPreviousHandoff = recon.reconciled;

    const nextOrdinal = await this.store.getNextRunOrdinal(thread.id);

    // Step 2: Query only the needed delta runs via indexed SQLite/HTTP lookup
    const session = getOrInitSession(thread, toProvider);
    const cursor = Math.max(
      session.deliveredUpToOrdinal,
      session.lastCompletedRunOrdinal,
    );
    const needsFullContext = session.nativeSessionId === null || cursor === 0;
    const deltaRuns = await this.store.getDeltaRuns(
      thread.id,
      needsFullContext ? 0 : cursor,
    );

    const handoff = prepareProviderHandoff({
      thread: { ...thread, runs: deltaRuns },
      toProvider,
      targetRunOrdinal: nextOrdinal,
      budget: options.budget ?? DEFAULT_HISTORY_BUDGET,
    });

    const now = new Date().toISOString();
    if (handoff) {
      handoff.delivery = {
        status: "pending",
        nativeSessionId: session.nativeSessionId,
        attemptCount: 1,
        updatedAt: now,
      };
    }

    const runId = `run_${randomUUID().slice(0, 12)}`;
    const run: ThreadRun = {
      id: runId,
      ordinal: nextOrdinal,
      provider: toProvider,
      nativeSessionId: session.nativeSessionId,
      status: "running",
      prompt: options.prompt.trim(),
      items: [],
      startedAt: now,
      completedAt: null,
    };

    // Persist BEFORE calling the external CLI (ACID BEGIN IMMEDIATE)
    await this.store.recordPendingTurn({
      threadId: thread.id,
      toProvider,
      run,
      handoff,
    });

    const effectivePrompt = composeEffectivePrompt(
      handoff ? handoff.renderedContext : null,
      options.prompt,
    );

    let result;
    try {
      result = await adapter.executeTurn({
        threadId: thread.id,
        cwd: thread.cwd,
        nativeSessionId: session.nativeSessionId,
        userPrompt: options.prompt.trim(),
        effectivePrompt,
        handoffId: handoff?.id,
        timeoutMs: options.timeoutMs,
      });
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      result = {
        outcome: "ambiguous_interrupted" as const,
        nativeSessionId: session.nativeSessionId,
        nativeLogPath: session.nativeLogPath,
        items: [],
        assistantText: "",
        error: msg,
      };
    }

    const doneAt = new Date().toISOString();
    const normalizedItems: StructuredItem[] = result.items.map((item, idx) => ({
      ...item,
      id: item.id || `${runId}:item_${idx}`,
      runOrdinal: nextOrdinal,
      provider: toProvider,
    }));

    if (result.outcome === "accepted_completed") {
      const finalItems = ensureUserAndAssistantItems(
        run,
        normalizedItems,
        result.assistantText,
        doneAt,
      );
      const updatedThread = await this.store.commitTurnOutcome({
        threadId: thread.id,
        provider: toProvider,
        runId,
        runOrdinal: nextOrdinal,
        status: "completed",
        completedAt: doneAt,
        nativeSessionId: result.nativeSessionId,
        nativeLogPath: result.nativeLogPath,
        items: finalItems,
        advanceDeliveredUpToOrdinal: Math.max(
          nextOrdinal,
          handoff ? handoff.coveredRunOrdinals.to : 0,
        ),
        advanceLastCompletedOrdinal: nextOrdinal,
        ...(handoff
          ? {
              handoffUpdate: {
                handoffId: handoff.id,
                status: "delivered" as const,
                nativeSessionId: result.nativeSessionId,
                confirmedAt: doneAt,
              },
            }
          : {}),
      });
      const updatedRun =
        updatedThread.runs.find((r) => r.id === runId) ?? run;
      const updatedHandoff = handoff
        ? (updatedThread.handoffs.find((h) => h.id === handoff.id) ?? handoff)
        : null;
      return {
        thread: updatedThread,
        run: updatedRun,
        handoff: updatedHandoff,
        reconciledPreviousHandoff,
      };
    }

    if (result.outcome === "rejected_before_acceptance") {
      const errMsg = result.error ?? "Turn rejected before acceptance";
      const updatedThread = await this.store.commitTurnOutcome({
        threadId: thread.id,
        provider: toProvider,
        runId,
        runOrdinal: nextOrdinal,
        status: "failed",
        completedAt: doneAt,
        error: errMsg,
        nativeSessionId: result.nativeSessionId,
        nativeLogPath: result.nativeLogPath,
        items: normalizedItems,
        ...(handoff
          ? {
              handoffUpdate: {
                handoffId: handoff.id,
                status: "unsent" as const,
                nativeSessionId: result.nativeSessionId,
                error: errMsg,
              },
            }
          : {}),
      });
      const updatedRun =
        updatedThread.runs.find((r) => r.id === runId) ?? run;
      const updatedHandoff = handoff
        ? (updatedThread.handoffs.find((h) => h.id === handoff.id) ?? handoff)
        : null;
      return {
        thread: updatedThread,
        run: updatedRun,
        handoff: updatedHandoff,
        reconciledPreviousHandoff,
      };
    }

    // Ambiguous / interrupted outcome: probe native log before finalizing delivery state
    const errMsg = result.error ?? "Turn interrupted with ambiguous outcome";
    let handoffStatus: "delivered" | "unsent" | "uncertain" = "uncertain";
    let advanceCursor = 0;

    if (handoff) {
      const probe = await adapter.probeDelivery({
        nativeSessionId: result.nativeSessionId ?? session.nativeSessionId,
        nativeLogPath: result.nativeLogPath ?? session.nativeLogPath,
        handoffId: handoff.id,
        cwd: thread.cwd,
      });
      if (probe === "delivered") {
        handoffStatus = "delivered";
        advanceCursor = handoff.coveredRunOrdinals.to;
      } else if (probe === "not_delivered") {
        handoffStatus = "unsent";
      } else {
        handoffStatus = "uncertain";
      }
    }

    const updatedThread = await this.store.commitTurnOutcome({
      threadId: thread.id,
      provider: toProvider,
      runId,
      runOrdinal: nextOrdinal,
      status: "interrupted",
      completedAt: doneAt,
      error: errMsg,
      nativeSessionId: result.nativeSessionId,
      nativeLogPath: result.nativeLogPath,
      items: normalizedItems,
      ...(advanceCursor > 0
        ? { advanceDeliveredUpToOrdinal: advanceCursor }
        : {}),
      ...(handoff
        ? {
            handoffUpdate: {
              handoffId: handoff.id,
              status: handoffStatus,
              nativeSessionId:
                result.nativeSessionId ?? session.nativeSessionId,
              ...(handoffStatus === "delivered" ? { confirmedAt: doneAt } : {}),
              error: errMsg,
            },
          }
        : {}),
    });

    const updatedRun = updatedThread.runs.find((r) => r.id === runId) ?? run;
    const updatedHandoff = handoff
      ? (updatedThread.handoffs.find((h) => h.id === handoff.id) ?? handoff)
      : null;
    return {
      thread: updatedThread,
      run: updatedRun,
      handoff: updatedHandoff,
      reconciledPreviousHandoff,
    };
  }

  /**
   * Manually resolve an uncertain handoff after operator inspection.
   */
  async resolveHandoff(params: {
    threadId: string;
    handoffId: string;
    resolution: "delivered" | "unsent";
  }): Promise<HandoffThread> {
    const now = new Date().toISOString();
    return this.store.updateHandoffDelivery({
      threadId: params.threadId,
      handoffId: params.handoffId,
      status: params.resolution,
      ...(params.resolution === "delivered" ? { confirmedAt: now } : {}),
    });
  }

  /**
   * Import structured turns from a native CLI session log (e.g., an interactive
   * session started in `hc`), avoiding PTY scrollback scraping.
   */
  async syncFromNativeLog(params: {
    threadId: string;
    provider: ProviderKind;
    logPath: string;
    nativeSessionId?: string;
    hcTerminal?: string;
  }): Promise<{ thread: HandoffThread; importedRuns: number }> {
    const adapter = this.getAdapter(params.provider);
    const startOrdinal = await this.store.getNextRunOrdinal(params.threadId);
    const imported = await adapter.importNativeLog({
      logPath: params.logPath,
      startOrdinal,
    });
    return this.store.importRuns({
      threadId: params.threadId,
      provider: params.provider,
      runs: imported,
      nativeSessionId: params.nativeSessionId,
      nativeLogPath: params.logPath,
      hcTerminal: params.hcTerminal,
    });
  }
}

function ensureUserAndAssistantItems(
  run: ThreadRun,
  items: StructuredItem[],
  assistantText: string,
  timestamp: string,
): StructuredItem[] {
  const result = [...items];
  const hasUser = result.some((i) => i.kind === "user_message");
  if (!hasUser && run.prompt.length > 0) {
    result.unshift({
      id: `${run.id}:user`,
      runOrdinal: run.ordinal,
      provider: run.provider,
      kind: "user_message",
      role: "user",
      text: run.prompt,
      timestamp: run.startedAt,
    });
  }
  const hasAssistant = result.some((i) => i.kind === "assistant_message");
  if (!hasAssistant && assistantText.trim().length > 0) {
    result.push({
      id: `${run.id}:assistant`,
      runOrdinal: run.ordinal,
      provider: run.provider,
      kind: "assistant_message",
      role: "assistant",
      text: assistantText.trim(),
      timestamp,
    });
  }
  return result;
}
