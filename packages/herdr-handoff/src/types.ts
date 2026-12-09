/**
 * Any coding agent identifier (e.g. "claude", "codex", "agy", "pi", "opencode", or custom).
 */
export type ProviderKind = string;

export const KNOWN_PROVIDERS = [
  "claude",
  "codex",
  "agy",
  "pi",
  "opencode",
] as const;

export function assertValidProvider(provider: string): ProviderKind {
  const normalized = provider.trim().toLowerCase();
  if (!/^[a-z0-9][a-z0-9._-]{0,31}$/.test(normalized)) {
    throw new Error(
      `Invalid provider "${provider}". Use lowercase letters, digits, '.', '_', or '-'.`,
    );
  }
  return normalized;
}

export function emptyProviderSession(
  provider: ProviderKind,
): ProviderSessionState {
  return {
    provider,
    nativeSessionId: null,
    nativeLogPath: null,
    hcTerminal: null,
    deliveredUpToOrdinal: 0,
    lastCompletedRunOrdinal: 0,
    updatedAt: null,
  };
}

export function getOrInitSession(
  thread: HandoffThread,
  provider: ProviderKind,
): ProviderSessionState {
  return thread.sessions[provider] ?? emptyProviderSession(provider);
}

export type StructuredItemKind =
  | "user_message"
  | "assistant_message"
  | "tool_call"
  | "tool_result"
  | "command_result"
  | "error";

export interface StructuredItem {
  id: string;
  runOrdinal: number;
  provider: ProviderKind;
  kind: StructuredItemKind;
  role: "user" | "assistant" | "tool" | "system";
  text: string;
  toolName?: string;
  command?: string;
  exitCode?: number | null;
  isError?: boolean;
  timestamp: string;
}

export type RunStatus = "running" | "completed" | "failed" | "interrupted";

export interface ThreadRun {
  id: string;
  ordinal: number;
  provider: ProviderKind;
  nativeSessionId: string | null;
  status: RunStatus;
  /** The user's clean current instruction without any injected handoff wrapper. */
  prompt: string;
  items: StructuredItem[];
  startedAt: string;
  completedAt: string | null;
  error?: string;
}

export interface ProviderSessionState {
  provider: ProviderKind;
  nativeSessionId: string | null;
  nativeLogPath: string | null;
  hcTerminal: string | null;
  /**
   * Highest thread run ordinal confirmed as delivered to (or executed by) this native session.
   * Advances ONLY after confirmed turn acceptance or verified reconciliation.
   */
  deliveredUpToOrdinal: number;
  /** Highest run ordinal that completed natively on this provider session. */
  lastCompletedRunOrdinal: number;
  updatedAt: string | null;
}

export type HandoffStrategy =
  | "full_thread_summary"
  | "delta_since_target_last_seen";

export type DeliveryStatus =
  | "pending"
  | "delivered"
  | "unsent"
  | "uncertain";

export interface HandoffDeliveryState {
  status: DeliveryStatus;
  nativeSessionId: string | null;
  attemptCount: number;
  updatedAt: string;
  confirmedAt?: string;
  error?: string;
}

export interface ContextHandoffRecord {
  id: string;
  threadId: string;
  fromProviders: ProviderKind[];
  toProvider: ProviderKind;
  targetRunOrdinal: number;
  coveredRunOrdinals: {
    from: number;
    to: number;
  };
  strategy: HandoffStrategy;
  payloadHash: string;
  renderedContext: string;
  selectedItemIds: string[];
  omittedItems: number;
  omittedItemIds: string[];
  createdAt: string;
  delivery: HandoffDeliveryState;
}

export interface WorktreeInfo {
  cwd: string;
  gitRoot: string | null;
  gitBranch: string | null;
}

export interface HandoffThread {
  version: 1;
  id: string;
  cwd: string;
  gitRoot: string | null;
  gitBranch: string | null;
  activeProvider: ProviderKind;
  /** Optional supervisor `hc` terminal address/name to notify when a child agent finishes a turn. */
  parentTerminal: string | null;
  /** Provider running in `parentTerminal` (prevents self-pinging when the supervisor itself finishes a turn). */
  parentProvider: ProviderKind | null;
  createdAt: string;
  updatedAt: string;
  sessions: Record<ProviderKind, ProviderSessionState>;
  runs: ThreadRun[];
  handoffs: ContextHandoffRecord[];
}

export interface HistoryBudget {
  /** Maximum total character budget for rendered history entries. */
  maxChars: number;
  /** Maximum characters kept per tool/command output item. */
  maxToolOutputChars: number;
  /** Maximum characters kept for the pinned first user request if it is huge. */
  maxFirstRequestChars: number;
}

export const DEFAULT_HISTORY_BUDGET: HistoryBudget = {
  maxChars: 12_000,
  maxToolOutputChars: 1_200,
  maxFirstRequestChars: 2_000,
};

export interface AdapterTurnRequest {
  threadId: string;
  cwd: string;
  nativeSessionId: string | null;
  /** Clean user instruction. */
  userPrompt: string;
  /** Full prompt to send to the CLI (includes handoff context when switching). */
  effectivePrompt: string;
  /** Optional handoff ID embedded in the prompt for delivery verification. */
  handoffId?: string;
  timeoutMs?: number;
}

export type TurnOutcome =
  | "accepted_completed"
  | "rejected_before_acceptance"
  | "ambiguous_interrupted";

export interface AdapterTurnResult {
  outcome: TurnOutcome;
  nativeSessionId: string | null;
  nativeLogPath: string | null;
  items: StructuredItem[];
  assistantText: string;
  error?: string;
}

export type DeliveryProbeResult = "delivered" | "not_delivered" | "unknown";

export interface ProviderAdapter {
  readonly provider: ProviderKind;
  executeTurn(req: AdapterTurnRequest): Promise<AdapterTurnResult>;
  probeDelivery(params: {
    nativeSessionId: string | null;
    nativeLogPath: string | null;
    handoffId: string;
    cwd: string;
  }): Promise<DeliveryProbeResult>;
  importNativeLog(params: {
    logPath: string;
    startOrdinal: number;
  }): Promise<ThreadRun[]>;
}
