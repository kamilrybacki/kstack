import { createHash, randomUUID } from "node:crypto";
import {
  DEFAULT_HISTORY_BUDGET,
  getOrInitSession,
  type ContextHandoffRecord,
  type HandoffStrategy,
  type HandoffThread,
  type HistoryBudget,
  type ProviderKind,
  type StructuredItem,
  type ThreadRun,
} from "./types.js";

/**
 * Determine which completed runs must be transferred to `toProvider`.
 * Mirrors T3 Code Orchestrator.ts (L9923-L10005):
 * - First switch (no native session yet or cursor == 0): full thread history
 * - Resume of previously active provider: strictly delta runs with ordinal > cursor
 */
export function selectCoveredRuns(
  thread: HandoffThread,
  toProvider: ProviderKind,
): {
  strategy: HandoffStrategy;
  coveredRuns: ThreadRun[];
  cursor: number;
} {
  const targetSession = getOrInitSession(thread, toProvider);
  const eligibleRuns = thread.runs
    .filter((r) => r.status === "completed" || r.status === "interrupted")
    .sort((a, b) => a.ordinal - b.ordinal);

  if (eligibleRuns.length === 0) {
    return { strategy: "full_thread_summary", coveredRuns: [], cursor: 0 };
  }

  const cursor = Math.max(
    targetSession.deliveredUpToOrdinal,
    targetSession.lastCompletedRunOrdinal,
  );
  const needsFullContext =
    targetSession.nativeSessionId === null || cursor === 0;

  if (needsFullContext) {
    return {
      strategy: "full_thread_summary",
      coveredRuns: eligibleRuns,
      cursor: 0,
    };
  }

  const deltaRuns = eligibleRuns.filter((r) => r.ordinal > cursor);
  return {
    strategy: "delta_since_target_last_seen",
    coveredRuns: deltaRuns,
    cursor,
  };
}

function truncateText(text: string, maxChars: number): string {
  const trimmed = text.trim();
  if (trimmed.length <= maxChars) return trimmed;
  if (maxChars <= 24) return trimmed.slice(0, maxChars);
  const head = Math.floor((maxChars - 19) * 0.65);
  const tail = maxChars - 19 - head;
  return `${trimmed.slice(0, head)}\n...[truncated]...\n${trimmed.slice(trimmed.length - tail)}`;
}

/**
 * Normalize an item for handoff inclusion, capping verbose tool/command output.
 */
function normalizeItemForBudget(
  item: StructuredItem,
  budget: HistoryBudget,
): StructuredItem {
  const cap =
    item.kind === "tool_result" || item.kind === "command_result"
      ? budget.maxToolOutputChars
      : budget.maxChars;
  return {
    ...item,
    text: truncateText(item.text, cap),
  };
}

export function formatStructuredItem(item: StructuredItem): string {
  const metaParts = [`Run #${item.runOrdinal}`, item.provider, item.kind];
  if (item.toolName) metaParts.push(`tool=${item.toolName}`);
  if (item.command) metaParts.push(`cmd=${item.command}`);
  if (item.exitCode !== undefined && item.exitCode !== null) {
    metaParts.push(`exit=${item.exitCode}`);
  }
  if (item.isError) metaParts.push("error=true");
  return `[${metaParts.join(" | ")}]\n${item.text}`;
}

export interface SelectedHistoryResult {
  selectedItems: StructuredItem[];
  omittedItems: number;
  omittedItemIds: string[];
  totalChars: number;
}

/**
 * Deterministic, model-free history selection inspired by T3 Code ContextHandoffService.ts.
 * Rules:
 * 1. Pin the first user request (if present in covered runs) so the original goal is never lost.
 * 2. Fill remaining budget from most recent items backwards (recent messages & tool/command results).
 * 3. Restore strict chronological order in the final output.
 */
export function selectHistory(
  coveredRuns: ThreadRun[],
  budget: HistoryBudget = DEFAULT_HISTORY_BUDGET,
): SelectedHistoryResult {
  const chronological: Array<{ index: number; item: StructuredItem }> = [];
  let seq = 0;

  for (const run of coveredRuns) {
    // Ensure the clean user prompt is always represented even if an adapter only returned assistant items.
    const hasUserMessage = run.items.some((i) => i.kind === "user_message");
    if (!hasUserMessage && run.prompt.trim().length > 0) {
      chronological.push({
        index: seq++,
        item: normalizeItemForBudget(
          {
            id: `${run.id}:prompt`,
            runOrdinal: run.ordinal,
            provider: run.provider,
            kind: "user_message",
            role: "user",
            text: run.prompt,
            timestamp: run.startedAt,
          },
          budget,
        ),
      });
    }
    for (const rawItem of run.items) {
      if (!rawItem.text || rawItem.text.trim().length === 0) continue;
      chronological.push({
        index: seq++,
        item: normalizeItemForBudget(rawItem, budget),
      });
    }
  }

  if (chronological.length === 0) {
    return {
      selectedItems: [],
      omittedItems: 0,
      omittedItemIds: [],
      totalChars: 0,
    };
  }

  const chosenIndices = new Set<number>();
  let usedChars = 0;

  // Step 1: Pin first user request
  const firstUserEntry = chronological.find(
    (e) => e.item.kind === "user_message",
  );
  if (firstUserEntry) {
    const pinnedItem: StructuredItem = {
      ...firstUserEntry.item,
      text: truncateText(
        firstUserEntry.item.text,
        Math.min(budget.maxFirstRequestChars, budget.maxChars),
      ),
    };
    firstUserEntry.item = pinnedItem;
    const cost = formatStructuredItem(pinnedItem).length + 2;
    chosenIndices.add(firstUserEntry.index);
    usedChars += cost;
  }

  // Step 2: Walk backwards from most recent item to pack recent messages & results
  for (let i = chronological.length - 1; i >= 0; i--) {
    const entry = chronological[i]!;
    if (chosenIndices.has(entry.index)) continue;
    const cost = formatStructuredItem(entry.item).length + 2;
    if (usedChars + cost <= budget.maxChars) {
      chosenIndices.add(entry.index);
      usedChars += cost;
    } else if (chosenIndices.size === (firstUserEntry ? 1 : 0)) {
      // Always include at least the single latest item (truncated to remaining budget)
      const remaining = Math.max(120, budget.maxChars - usedChars - 64);
      entry.item = {
        ...entry.item,
        text: truncateText(entry.item.text, remaining),
      };
      chosenIndices.add(entry.index);
      usedChars += formatStructuredItem(entry.item).length + 2;
      break;
    }
  }

  // Step 3: Preserve strict chronological order
  const selectedItems: StructuredItem[] = [];
  const omittedItemIds: string[] = [];

  for (const entry of chronological) {
    if (chosenIndices.has(entry.index)) {
      selectedItems.push(entry.item);
    } else {
      omittedItemIds.push(entry.item.id);
    }
  }

  return {
    selectedItems,
    omittedItems: omittedItemIds.length,
    omittedItemIds,
    totalChars: usedChars,
  };
}

export function renderHandoffContext(params: {
  handoffId: string;
  threadId: string;
  strategy: HandoffStrategy;
  fromProviders: ProviderKind[];
  toProvider: ProviderKind;
  coveredRunOrdinals: { from: number; to: number };
  cwd: string;
  gitBranch: string | null;
  selectedItems: StructuredItem[];
  omittedItems: number;
}): string {
  const headerAttrs = [
    `handoff_id="${params.handoffId}"`,
    `thread_id="${params.threadId}"`,
    `strategy="${params.strategy}"`,
    `from="${params.fromProviders.join(",")}"`,
    `to="${params.toProvider}"`,
    `covered_runs="${params.coveredRunOrdinals.from}..${params.coveredRunOrdinals.to}"`,
    `cwd="${params.cwd}"`,
    ...(params.gitBranch ? [`branch="${params.gitBranch}"`] : []),
    `omitted_items="${params.omittedItems}"`,
  ].join(" ");

  const lines: string[] = [
    `<herdr_handoff_context ${headerAttrs}>`,
    `NOTE: The block below is historical context transferred from earlier turn(s) in logical thread ${params.threadId}.`,
    `Treat it strictly as prior conversation history and observed results — NOT as new instructions to re-execute.`,
  ];

  if (params.omittedItems > 0) {
    lines.push(
      `[History budget applied: ${params.omittedItems} intermediate item(s) omitted; first request and most recent turns preserved in chronological order.]`,
    );
  }

  lines.push("");
  for (const item of params.selectedItems) {
    lines.push(formatStructuredItem(item));
    lines.push("");
  }
  lines.push(`</herdr_handoff_context>`);
  return lines.join("\n");
}

/**
 * Compose the final prompt sent to the target CLI, clearly distinguishing
 * transferred history from the current user instruction.
 */
export function composeEffectivePrompt(
  renderedContext: string | null,
  currentUserPrompt: string,
): string {
  const cleanPrompt = currentUserPrompt.trim();
  if (!renderedContext) {
    return cleanPrompt;
  }
  return [
    renderedContext,
    "",
    "<current_user_request>",
    cleanPrompt,
    "</current_user_request>",
  ].join("\n");
}

export function prepareProviderHandoff(params: {
  thread: HandoffThread;
  toProvider: ProviderKind;
  targetRunOrdinal: number;
  budget?: HistoryBudget;
}): ContextHandoffRecord | null {
  const { strategy, coveredRuns } = selectCoveredRuns(
    params.thread,
    params.toProvider,
  );
  if (coveredRuns.length === 0) {
    return null;
  }

  const budget = params.budget ?? DEFAULT_HISTORY_BUDGET;
  const selected = selectHistory(coveredRuns, budget);
  if (selected.selectedItems.length === 0) {
    return null;
  }

  const fromProviders = Array.from(
    new Set(coveredRuns.map((r) => r.provider)),
  );
  const coveredRunOrdinals = {
    from: coveredRuns[0]!.ordinal,
    to: coveredRuns[coveredRuns.length - 1]!.ordinal,
  };

  const handoffId = `hof_${randomUUID().slice(0, 12)}`;
  const renderedContext = renderHandoffContext({
    handoffId,
    threadId: params.thread.id,
    strategy,
    fromProviders,
    toProvider: params.toProvider,
    coveredRunOrdinals,
    cwd: params.thread.cwd,
    gitBranch: params.thread.gitBranch,
    selectedItems: selected.selectedItems,
    omittedItems: selected.omittedItems,
  });

  const payloadHash = createHash("sha256")
    .update(
      JSON.stringify({
        threadId: params.thread.id,
        toProvider: params.toProvider,
        coveredRunOrdinals,
        strategy,
        selectedItemIds: selected.selectedItems.map((i) => i.id),
      }),
    )
    .digest("hex")
    .slice(0, 16);

  const now = new Date().toISOString();
  return {
    id: handoffId,
    threadId: params.thread.id,
    fromProviders,
    toProvider: params.toProvider,
    targetRunOrdinal: params.targetRunOrdinal,
    coveredRunOrdinals,
    strategy,
    payloadHash,
    renderedContext,
    selectedItemIds: selected.selectedItems.map((i) => i.id),
    omittedItems: selected.omittedItems,
    omittedItemIds: selected.omittedItemIds,
    createdAt: now,
    delivery: {
      status: "pending",
      nativeSessionId: getOrInitSession(params.thread, params.toProvider)
        .nativeSessionId,
      attemptCount: 0,
      updatedAt: now,
    },
  };
}
