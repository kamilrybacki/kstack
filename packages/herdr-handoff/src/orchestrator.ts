import { randomUUID } from "node:crypto";
import {
  composeEffectivePrompt,
  prepareProviderHandoff,
} from "./handoff-service.js";
import type { ThreadStore } from "./store.js";
import {
  DEFAULT_HISTORY_BUDGET,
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
    private readonly store: ThreadStore,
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
   * a new send. Mirrors T3 Code ContextHandoffDelivery.ts (L132-L164):
   * - Never blindly re-inject when prior delivery status is pending/uncertain.
   * - Probe native session log / adapter to confirm whether the handoff actually landed.
   */
  private async reconcilePendingHandoffs(
    thread: HandoffThread,
    toProvider: ProviderKind,
    adapter: ProviderAdapter,
  ): Promise<ContextHandoffRecord | null> {
    const unresolved = thread.handoffs.filter(
      (h) =>
        h.toProvider === toProvider &&
        (h.delivery.status === "pending" || h.delivery.status === "uncertain"),
    );

    if (unresolved.length === 0) {
      return null;
    }

    let lastReconciled: ContextHandoffRecord | null = null;
    const session = thread.sessions[toProvider];

    for (const handoff of unresolved) {
      const probe = await adapter.probeDelivery({
        nativeSessionId:
          handoff.delivery.nativeSessionId ?? session.nativeSessionId,
        nativeLogPath: session.nativeLogPath,
        handoffId: handoff.id,
        cwd: thread.cwd,
      });

      const now = new Date().toISOString();
      if (probe === "delivered") {
        handoff.delivery.status = "delivered";
        handoff.delivery.confirmedAt = now;
        handoff.delivery.updatedAt = now;
        handoff.delivery.error = undefined;
        session.deliveredUpToOrdinal = Math.max(
          session.deliveredUpToOrdinal,
          handoff.coveredRunOrdinals.to,
        );
        session.updatedAt = now;
        this.store.save(thread);
        lastReconciled = handoff;
      } else if (probe === "not_delivered") {
        handoff.delivery.status = "unsent";
        handoff.delivery.updatedAt = now;
        this.store.save(thread);
        lastReconciled = handoff;
      } else {
        handoff.delivery.status = "uncertain";
        handoff.delivery.updatedAt = now;
        this.store.save(thread);
        throw new ContextHandoffDeliveryUncertainError(
          thread.id,
          handoff.id,
          toProvider,
        );
      }
    }

    return lastReconciled;
  }

  /**
   * Execute a turn on the active or newly selected provider.
   * Automatically computes full vs delta handoff when switching providers (or when
   * target session has unseen runs), persists delivery as `pending` before calling
   * the adapter, and commits `delivered` + cursor advance ONLY after confirmed acceptance.
   */
  async sendTurn(options: SendTurnOptions): Promise<SendTurnResult> {
    const thread = this.store.load(options.threadId);
    const toProvider = options.provider ?? thread.activeProvider;
    const adapter = this.getAdapter(toProvider);

    // Step 1: Reconcile any prior pending/uncertain handoff for target provider
    const reconciledPreviousHandoff = await this.reconcilePendingHandoffs(
      thread,
      toProvider,
      adapter,
    );

    const nextOrdinal =
      thread.runs.length === 0
        ? 1
        : Math.max(...thread.runs.map((r) => r.ordinal)) + 1;

    // Step 2: Prepare handoff (full on first switch, strictly delta on resume, null if already up to date)
    const handoff = prepareProviderHandoff({
      thread,
      toProvider,
      targetRunOrdinal: nextOrdinal,
      budget: options.budget ?? DEFAULT_HISTORY_BUDGET,
    });

    const session = thread.sessions[toProvider];
    const now = new Date().toISOString();

    if (handoff) {
      handoff.delivery = {
        status: "pending",
        nativeSessionId: session.nativeSessionId,
        attemptCount: 1,
        updatedAt: now,
      };
      thread.handoffs.push(handoff);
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
    thread.runs.push(run);
    thread.activeProvider = toProvider;

    // Persist BEFORE calling the external CLI (crash-safe pending state)
    this.store.save(thread);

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
    if (result.nativeSessionId) {
      session.nativeSessionId = result.nativeSessionId;
      run.nativeSessionId = result.nativeSessionId;
    }
    if (result.nativeLogPath) {
      session.nativeLogPath = result.nativeLogPath;
    }

    // Stamp runOrdinal & provider on all returned items
    const normalizedItems: StructuredItem[] = result.items.map((item, idx) => ({
      ...item,
      id: item.id || `${runId}:item_${idx}`,
      runOrdinal: nextOrdinal,
      provider: toProvider,
    }));

    if (result.outcome === "accepted_completed") {
      run.status = "completed";
      run.completedAt = doneAt;
      run.items = ensureUserAndAssistantItems(
        run,
        normalizedItems,
        result.assistantText,
        doneAt,
      );

      session.lastCompletedRunOrdinal = Math.max(
        session.lastCompletedRunOrdinal,
        nextOrdinal,
      );
      session.deliveredUpToOrdinal = Math.max(
        session.deliveredUpToOrdinal,
        nextOrdinal,
        handoff ? handoff.coveredRunOrdinals.to : 0,
      );
      session.updatedAt = doneAt;

      if (handoff) {
        handoff.delivery.status = "delivered";
        handoff.delivery.nativeSessionId = session.nativeSessionId;
        handoff.delivery.confirmedAt = doneAt;
        handoff.delivery.updatedAt = doneAt;
        handoff.delivery.error = undefined;
      }

      this.store.save(thread);
      return { thread, run, handoff, reconciledPreviousHandoff };
    }

    if (result.outcome === "rejected_before_acceptance") {
      run.status = "failed";
      run.completedAt = doneAt;
      run.error = result.error ?? "Turn rejected before acceptance";
      run.items = normalizedItems;

      if (handoff) {
        handoff.delivery.status = "unsent";
        handoff.delivery.nativeSessionId = session.nativeSessionId;
        handoff.delivery.updatedAt = doneAt;
        handoff.delivery.error = run.error;
      }

      this.store.save(thread);
      return { thread, run, handoff, reconciledPreviousHandoff };
    }

    // Ambiguous / interrupted outcome: probe native log before finalizing delivery state
    run.status = "interrupted";
    run.completedAt = doneAt;
    run.error = result.error ?? "Turn interrupted with ambiguous outcome";
    run.items = normalizedItems;

    if (handoff) {
      handoff.delivery.nativeSessionId = session.nativeSessionId;
      handoff.delivery.error = run.error;
      const probe = await adapter.probeDelivery({
        nativeSessionId: session.nativeSessionId,
        nativeLogPath: session.nativeLogPath,
        handoffId: handoff.id,
        cwd: thread.cwd,
      });

      if (probe === "delivered") {
        handoff.delivery.status = "delivered";
        handoff.delivery.confirmedAt = doneAt;
        handoff.delivery.updatedAt = doneAt;
        session.deliveredUpToOrdinal = Math.max(
          session.deliveredUpToOrdinal,
          handoff.coveredRunOrdinals.to,
        );
        session.updatedAt = doneAt;
      } else if (probe === "not_delivered") {
        handoff.delivery.status = "unsent";
        handoff.delivery.updatedAt = doneAt;
      } else {
        handoff.delivery.status = "uncertain";
        handoff.delivery.updatedAt = doneAt;
      }
    }

    this.store.save(thread);
    return { thread, run, handoff, reconciledPreviousHandoff };
  }

  /**
   * Manually resolve an uncertain handoff after operator inspection.
   */
  resolveHandoff(params: {
    threadId: string;
    handoffId: string;
    resolution: "delivered" | "unsent";
  }): HandoffThread {
    const thread = this.store.load(params.threadId);
    const handoff = thread.handoffs.find((h) => h.id === params.handoffId);
    if (!handoff) {
      throw new Error(
        `Handoff ${params.handoffId} not found in thread ${params.threadId}`,
      );
    }

    const now = new Date().toISOString();
    const session = thread.sessions[handoff.toProvider];
    if (params.resolution === "delivered") {
      handoff.delivery.status = "delivered";
      handoff.delivery.confirmedAt = now;
      handoff.delivery.updatedAt = now;
      handoff.delivery.error = undefined;
      session.deliveredUpToOrdinal = Math.max(
        session.deliveredUpToOrdinal,
        handoff.coveredRunOrdinals.to,
      );
      session.updatedAt = now;
    } else {
      handoff.delivery.status = "unsent";
      handoff.delivery.updatedAt = now;
    }

    this.store.save(thread);
    return thread;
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
    const thread = this.store.load(params.threadId);
    const adapter = this.getAdapter(params.provider);
    const session = thread.sessions[params.provider];

    const startOrdinal =
      thread.runs.length === 0
        ? 1
        : Math.max(...thread.runs.map((r) => r.ordinal)) + 1;

    const imported = await adapter.importNativeLog({
      logPath: params.logPath,
      startOrdinal,
    });

    // Skip already-imported runs by matching existing run IDs
    const existingIds = new Set(thread.runs.map((r) => r.id));
    const fresh = imported.filter((r) => !existingIds.has(r.id));

    let nextOrd = startOrdinal;
    for (const run of fresh) {
      run.ordinal = nextOrd;
      run.items = run.items.map((item) => ({ ...item, runOrdinal: nextOrd }));
      if (params.nativeSessionId && !run.nativeSessionId) {
        run.nativeSessionId = params.nativeSessionId;
      }
      thread.runs.push(run);
      session.lastCompletedRunOrdinal = Math.max(
        session.lastCompletedRunOrdinal,
        nextOrd,
      );
      session.deliveredUpToOrdinal = Math.max(
        session.deliveredUpToOrdinal,
        nextOrd,
      );
      nextOrd++;
    }

    if (params.nativeSessionId) {
      session.nativeSessionId = params.nativeSessionId;
    } else if (fresh.length > 0 && fresh[0]!.nativeSessionId) {
      session.nativeSessionId = fresh[0]!.nativeSessionId;
    }
    session.nativeLogPath = params.logPath;
    if (params.hcTerminal) {
      session.hcTerminal = params.hcTerminal;
    }
    session.updatedAt = new Date().toISOString();
    thread.activeProvider = params.provider;

    this.store.save(thread);
    return { thread, importedRuns: fresh.length };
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
