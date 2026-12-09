import { execFileSync } from "node:child_process";
import { homedir } from "node:os";
import { join, resolve } from "node:path";
import type {
  ContextHandoffRecord,
  DeliveryStatus,
  HandoffThread,
  ProviderKind,
  ProviderSessionState,
  RunStatus,
  StructuredItem,
  ThreadRun,
  WorktreeInfo,
} from "./types.js";

export function defaultStateDir(): string {
  return (
    process.env.HERDR_HANDOFF_STATE_DIR ??
    join(homedir(), ".local", "state", "herdr-handoff")
  );
}

export function defaultDbPath(stateDir: string = defaultStateDir()): string {
  return join(stateDir, "handoff.db");
}

export function detectWorktreeInfo(cwd: string): WorktreeInfo {
  const absCwd = resolve(cwd);
  try {
    const gitRoot = execFileSync(
      "git",
      ["-C", absCwd, "rev-parse", "--show-toplevel"],
      { encoding: "utf8", stdio: ["ignore", "pipe", "ignore"] },
    ).trim();
    let gitBranch: string | null = null;
    try {
      gitBranch = execFileSync(
        "git",
        ["-C", absCwd, "rev-parse", "--abbrev-ref", "HEAD"],
        { encoding: "utf8", stdio: ["ignore", "pipe", "ignore"] },
      ).trim();
    } catch {
      gitBranch = null;
    }
    return { cwd: absCwd, gitRoot: gitRoot || null, gitBranch };
  } catch {
    return { cwd: absCwd, gitRoot: null, gitBranch: null };
  }
}

export interface ThreadSummary {
  id: string;
  cwd: string;
  gitRoot: string | null;
  gitBranch: string | null;
  activeProvider: ProviderKind;
  runCount: number;
  createdAt: string;
  updatedAt: string;
  sessions: Record<ProviderKind, ProviderSessionState>;
}

export interface CreateThreadInput {
  id?: string;
  cwd: string;
  initialProvider?: ProviderKind;
  parentTerminal?: string | null;
  parentProvider?: ProviderKind | null;
}

export interface RecordPendingTurnInput {
  threadId: string;
  toProvider: ProviderKind;
  run: ThreadRun;
  handoff: ContextHandoffRecord | null;
}

export interface CommitTurnOutcomeInput {
  threadId: string;
  provider: ProviderKind;
  runId: string;
  runOrdinal: number;
  status: RunStatus;
  completedAt: string;
  error?: string;
  nativeSessionId: string | null;
  nativeLogPath: string | null;
  items: StructuredItem[];
  advanceDeliveredUpToOrdinal?: number;
  advanceLastCompletedOrdinal?: number;
  handoffUpdate?: {
    handoffId: string;
    status: DeliveryStatus;
    nativeSessionId: string | null;
    confirmedAt?: string;
    error?: string;
  };
}

export interface UpdateHandoffDeliveryInput {
  threadId: string;
  handoffId: string;
  status: DeliveryStatus;
  confirmedAt?: string;
  error?: string;
  advanceDeliveredUpToOrdinal?: number;
}

export interface ImportRunsInput {
  threadId: string;
  provider: ProviderKind;
  runs: ThreadRun[];
  nativeSessionId?: string;
  nativeLogPath: string;
  hcTerminal?: string;
}

/**
 * Storage backend abstraction implemented by both:
 * - `SqliteThreadStore` (local SQLite WAL on homelab host, indexed queries + ACID transactions)
 * - `HttpThreadStore` (remote HTTP+JSON client for agents on the laptop)
 */
export interface ThreadStoreBackend {
  create(input: CreateThreadInput): Promise<HandoffThread>;
  load(threadId: string): Promise<HandoffThread>;
  findByCwd(cwd: string): Promise<HandoffThread | null>;
  exists(threadId: string): Promise<boolean>;
  list(): Promise<ThreadSummary[]>;
  getNextRunOrdinal(threadId: string): Promise<number>;
  getDeltaRuns(threadId: string, afterOrdinal: number): Promise<ThreadRun[]>;
  getUnresolvedHandoffs(
    threadId: string,
    toProvider: ProviderKind,
  ): Promise<ContextHandoffRecord[]>;
  recordPendingHandoff(
    threadId: string,
    handoff: ContextHandoffRecord,
  ): Promise<void>;
  recordPendingTurn(input: RecordPendingTurnInput): Promise<void>;
  commitTurnOutcome(input: CommitTurnOutcomeInput): Promise<HandoffThread>;
  updateHandoffDelivery(
    input: UpdateHandoffDeliveryInput,
  ): Promise<HandoffThread>;
  importRuns(
    input: ImportRunsInput,
  ): Promise<{ thread: HandoffThread; importedRuns: number }>;
  setActiveProvider(
    threadId: string,
    provider: ProviderKind,
  ): Promise<HandoffThread>;
  setHcTerminal(
    threadId: string,
    provider: ProviderKind,
    hcTerminal: string,
  ): Promise<HandoffThread>;
  setParent(
    threadId: string,
    parentTerminal: string | null,
    parentProvider?: ProviderKind | null,
  ): Promise<HandoffThread>;
  close(): void | Promise<void>;
}
