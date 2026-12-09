import Database from "better-sqlite3";
import { randomUUID } from "node:crypto";
import { mkdirSync } from "node:fs";
import { dirname, resolve } from "node:path";
import {
  defaultDbPath,
  detectWorktreeInfo,
  type CommitTurnOutcomeInput,
  type CreateThreadInput,
  type ImportRunsInput,
  type RecordPendingTurnInput,
  type ThreadStoreBackend,
  type ThreadSummary,
  type UpdateHandoffDeliveryInput,
} from "./store.js";
import {
  emptyProviderSession,
  type ContextHandoffRecord,
  type DeliveryStatus,
  type HandoffStrategy,
  type HandoffThread,
  type ProviderKind,
  type ProviderSessionState,
  type RunStatus,
  type StructuredItem,
  type StructuredItemKind,
  type ThreadRun,
} from "./types.js";

const SCHEMA_SQL = `
CREATE TABLE IF NOT EXISTS threads (
  id TEXT PRIMARY KEY,
  version INTEGER NOT NULL DEFAULT 1,
  cwd TEXT NOT NULL,
  git_root TEXT,
  git_branch TEXT,
  active_provider TEXT NOT NULL,
  parent_terminal TEXT,
  parent_provider TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS provider_sessions (
  thread_id TEXT NOT NULL,
  provider TEXT NOT NULL,
  native_session_id TEXT,
  native_log_path TEXT,
  hc_terminal TEXT,
  delivered_up_to_ordinal INTEGER NOT NULL DEFAULT 0,
  last_completed_run_ordinal INTEGER NOT NULL DEFAULT 0,
  updated_at TEXT,
  PRIMARY KEY (thread_id, provider),
  FOREIGN KEY (thread_id) REFERENCES threads(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS runs (
  id TEXT PRIMARY KEY,
  thread_id TEXT NOT NULL,
  ordinal INTEGER NOT NULL,
  provider TEXT NOT NULL,
  native_session_id TEXT,
  status TEXT NOT NULL,
  prompt TEXT NOT NULL,
  started_at TEXT NOT NULL,
  completed_at TEXT,
  error TEXT,
  UNIQUE (thread_id, ordinal),
  FOREIGN KEY (thread_id) REFERENCES threads(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS run_items (
  id TEXT NOT NULL,
  run_id TEXT NOT NULL,
  thread_id TEXT NOT NULL,
  run_ordinal INTEGER NOT NULL,
  seq INTEGER NOT NULL,
  provider TEXT NOT NULL,
  kind TEXT NOT NULL,
  role TEXT NOT NULL,
  text TEXT NOT NULL,
  tool_name TEXT,
  command TEXT,
  exit_code INTEGER,
  is_error INTEGER NOT NULL DEFAULT 0,
  timestamp TEXT NOT NULL,
  PRIMARY KEY (run_id, seq),
  FOREIGN KEY (run_id) REFERENCES runs(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS handoffs (
  id TEXT PRIMARY KEY,
  thread_id TEXT NOT NULL,
  from_providers_json TEXT NOT NULL,
  to_provider TEXT NOT NULL,
  target_run_ordinal INTEGER NOT NULL,
  covered_from INTEGER NOT NULL,
  covered_to INTEGER NOT NULL,
  strategy TEXT NOT NULL,
  payload_hash TEXT NOT NULL,
  rendered_context TEXT NOT NULL,
  selected_item_ids_json TEXT NOT NULL,
  omitted_items INTEGER NOT NULL DEFAULT 0,
  omitted_item_ids_json TEXT NOT NULL,
  created_at TEXT NOT NULL,
  delivery_status TEXT NOT NULL,
  delivery_native_session_id TEXT,
  delivery_attempt_count INTEGER NOT NULL DEFAULT 0,
  delivery_updated_at TEXT NOT NULL,
  delivery_confirmed_at TEXT,
  delivery_error TEXT,
  FOREIGN KEY (thread_id) REFERENCES threads(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_runs_thread_ordinal
  ON runs (thread_id, ordinal);

CREATE INDEX IF NOT EXISTS idx_items_thread_ordinal_seq
  ON run_items (thread_id, run_ordinal, seq);

CREATE INDEX IF NOT EXISTS idx_handoffs_unresolved
  ON handoffs (thread_id, to_provider, delivery_status);
`;

interface ThreadRow {
  id: string;
  version: number;
  cwd: string;
  git_root: string | null;
  git_branch: string | null;
  active_provider: ProviderKind;
  parent_terminal?: string | null;
  parent_provider?: ProviderKind | null;
  created_at: string;
  updated_at: string;
}

interface SessionRow {
  thread_id: string;
  provider: ProviderKind;
  native_session_id: string | null;
  native_log_path: string | null;
  hc_terminal: string | null;
  delivered_up_to_ordinal: number;
  last_completed_run_ordinal: number;
  updated_at: string | null;
}

interface RunRow {
  id: string;
  thread_id: string;
  ordinal: number;
  provider: ProviderKind;
  native_session_id: string | null;
  status: RunStatus;
  prompt: string;
  started_at: string;
  completed_at: string | null;
  error: string | null;
}

interface ItemRow {
  id: string;
  run_id: string;
  run_ordinal: number;
  seq: number;
  provider: ProviderKind;
  kind: StructuredItemKind;
  role: "user" | "assistant" | "tool" | "system";
  text: string;
  tool_name: string | null;
  command: string | null;
  exit_code: number | null;
  is_error: number;
  timestamp: string;
}

interface HandoffRow {
  id: string;
  thread_id: string;
  from_providers_json: string;
  to_provider: ProviderKind;
  target_run_ordinal: number;
  covered_from: number;
  covered_to: number;
  strategy: HandoffStrategy;
  payload_hash: string;
  rendered_context: string;
  selected_item_ids_json: string;
  omitted_items: number;
  omitted_item_ids_json: string;
  created_at: string;
  delivery_status: DeliveryStatus;
  delivery_native_session_id: string | null;
  delivery_attempt_count: number;
  delivery_updated_at: string;
  delivery_confirmed_at: string | null;
  delivery_error: string | null;
}

function mapSession(row: SessionRow): ProviderSessionState {
  return {
    provider: row.provider,
    nativeSessionId: row.native_session_id,
    nativeLogPath: row.native_log_path,
    hcTerminal: row.hc_terminal,
    deliveredUpToOrdinal: row.delivered_up_to_ordinal,
    lastCompletedRunOrdinal: row.last_completed_run_ordinal,
    updatedAt: row.updated_at,
  };
}

function mapItem(row: ItemRow): StructuredItem {
  return {
    id: row.id,
    runOrdinal: row.run_ordinal,
    provider: row.provider,
    kind: row.kind,
    role: row.role,
    text: row.text,
    ...(row.tool_name !== null ? { toolName: row.tool_name } : {}),
    ...(row.command !== null ? { command: row.command } : {}),
    ...(row.exit_code !== null ? { exitCode: row.exit_code } : {}),
    ...(row.is_error ? { isError: true } : {}),
    timestamp: row.timestamp,
  };
}

function mapHandoff(row: HandoffRow): ContextHandoffRecord {
  return {
    id: row.id,
    threadId: row.thread_id,
    fromProviders: JSON.parse(row.from_providers_json) as ProviderKind[],
    toProvider: row.to_provider,
    targetRunOrdinal: row.target_run_ordinal,
    coveredRunOrdinals: {
      from: row.covered_from,
      to: row.covered_to,
    },
    strategy: row.strategy,
    payloadHash: row.payload_hash,
    renderedContext: row.rendered_context,
    selectedItemIds: JSON.parse(row.selected_item_ids_json) as string[],
    omittedItems: row.omitted_items,
    omittedItemIds: JSON.parse(row.omitted_item_ids_json) as string[],
    createdAt: row.created_at,
    delivery: {
      status: row.delivery_status,
      nativeSessionId: row.delivery_native_session_id,
      attemptCount: row.delivery_attempt_count,
      updatedAt: row.delivery_updated_at,
      ...(row.delivery_confirmed_at
        ? { confirmedAt: row.delivery_confirmed_at }
        : {}),
      ...(row.delivery_error ? { error: row.delivery_error } : {}),
    },
  };
}

/**
 * Indexed SQLite (WAL mode) thread store with ACID transactions.
 * Avoids O(N) JSON rewrites, supports indexed delta queries (`ordinal > cursor`),
 * lightweight `list()` without loading `run_items`, and concurrent multi-terminal access.
 */
export class SqliteThreadStore implements ThreadStoreBackend {
  private readonly db: Database.Database;
  public readonly dbPath: string;

  constructor(dbPathOrStateDir?: string) {
    if (!dbPathOrStateDir) {
      this.dbPath = defaultDbPath();
    } else if (
      dbPathOrStateDir === ":memory:" ||
      dbPathOrStateDir.endsWith(".db") ||
      dbPathOrStateDir.endsWith(".sqlite")
    ) {
      this.dbPath = dbPathOrStateDir;
    } else {
      this.dbPath = defaultDbPath(dbPathOrStateDir);
    }

    if (this.dbPath !== ":memory:") {
      mkdirSync(dirname(this.dbPath), { recursive: true });
    }

    this.db = new Database(this.dbPath);
    this.db.pragma("journal_mode = WAL");
    this.db.pragma("foreign_keys = ON");
    this.db.pragma("busy_timeout = 5000");
    this.db.exec(SCHEMA_SQL);
    // Idempotent column migration for existing SQLite databases
    const cols = new Set(
      (
        this.db.prepare(`PRAGMA table_info(threads)`).all() as Array<{
          name: string;
        }>
      ).map((c) => c.name),
    );
    if (!cols.has("parent_terminal")) {
      this.db.exec(`ALTER TABLE threads ADD COLUMN parent_terminal TEXT`);
    }
    if (!cols.has("parent_provider")) {
      this.db.exec(`ALTER TABLE threads ADD COLUMN parent_provider TEXT`);
    }
  }

  close(): void {
    this.db.close();
  }

  private assertValidId(threadId: string): void {
    if (!/^[a-zA-Z0-9._-]+$/.test(threadId)) {
      throw new Error(`Invalid thread ID: ${threadId}`);
    }
  }

  private loadSessionsSync(
    threadId: string,
  ): Record<ProviderKind, ProviderSessionState> {
    const rows = this.db
      .prepare(`SELECT * FROM provider_sessions WHERE thread_id = ?`)
      .all(threadId) as SessionRow[];
    const map: Record<ProviderKind, ProviderSessionState> = {};
    for (const r of rows) {
      map[r.provider] = mapSession(r);
    }
    return map;
  }

  private hydrateRunsSync(runRows: RunRow[]): ThreadRun[] {
    if (runRows.length === 0) return [];
    const itemsStmt = this.db.prepare(
      `SELECT * FROM run_items WHERE run_id = ? ORDER BY seq ASC`,
    );
    return runRows.map((r) => {
      const itemRows = itemsStmt.all(r.id) as ItemRow[];
      return {
        id: r.id,
        ordinal: r.ordinal,
        provider: r.provider,
        nativeSessionId: r.native_session_id,
        status: r.status,
        prompt: r.prompt,
        items: itemRows.map(mapItem),
        startedAt: r.started_at,
        completedAt: r.completed_at,
        ...(r.error ? { error: r.error } : {}),
      };
    });
  }

  private loadSync(threadId: string): HandoffThread {
    const row = this.db
      .prepare(`SELECT * FROM threads WHERE id = ?`)
      .get(threadId) as ThreadRow | undefined;
    if (!row) {
      throw new Error(`Thread not found: ${threadId}`);
    }
    const sessions = this.loadSessionsSync(threadId);
    const runRows = this.db
      .prepare(`SELECT * FROM runs WHERE thread_id = ? ORDER BY ordinal ASC`)
      .all(threadId) as RunRow[];
    const runs = this.hydrateRunsSync(runRows);
    const handoffRows = this.db
      .prepare(
        `SELECT * FROM handoffs WHERE thread_id = ? ORDER BY target_run_ordinal ASC, created_at ASC`,
      )
      .all(threadId) as HandoffRow[];

    return {
      version: 1,
      id: row.id,
      cwd: row.cwd,
      gitRoot: row.git_root,
      gitBranch: row.git_branch,
      activeProvider: row.active_provider,
      parentTerminal: row.parent_terminal ?? null,
      parentProvider: row.parent_provider ?? null,
      createdAt: row.created_at,
      updatedAt: row.updated_at,
      sessions,
      runs,
      handoffs: handoffRows.map(mapHandoff),
    };
  }

  async create(input: CreateThreadInput): Promise<HandoffThread> {
    const id = input.id ?? `thr_${randomUUID().slice(0, 12)}`;
    this.assertValidId(id);
    const now = new Date().toISOString();
    const wt = detectWorktreeInfo(input.cwd);
    const initialProvider = input.initialProvider ?? "claude";

    const tx = this.db.transaction(() => {
      const existing = this.db
        .prepare(`SELECT id FROM threads WHERE id = ?`)
        .get(id);
      if (existing) {
        throw new Error(`Thread already exists: ${id}`);
      }
      this.db
        .prepare(
          `INSERT INTO threads (id, version, cwd, git_root, git_branch, active_provider, parent_terminal, parent_provider, created_at, updated_at)
           VALUES (?, 1, ?, ?, ?, ?, ?, ?, ?, ?)`,
        )
        .run(
          id,
          wt.cwd,
          wt.gitRoot,
          wt.gitBranch,
          initialProvider,
          input.parentTerminal ?? null,
          input.parentProvider ?? null,
          now,
          now,
        );

      const insSess = this.db.prepare(
        `INSERT OR IGNORE INTO provider_sessions (thread_id, provider, delivered_up_to_ordinal, last_completed_run_ordinal)
         VALUES (?, ?, 0, 0)`,
      );
      insSess.run(id, initialProvider);
    });

    tx.immediate();
    return this.loadSync(id);
  }

  async load(threadId: string): Promise<HandoffThread> {
    return this.loadSync(threadId);
  }

  async findByCwd(cwd: string): Promise<HandoffThread | null> {
    const absCwd = resolve(cwd);
    const row = this.db
      .prepare(
        `SELECT id FROM threads WHERE cwd = ? ORDER BY updated_at DESC LIMIT 1`,
      )
      .get(absCwd) as { id: string } | undefined;
    return row ? this.loadSync(row.id) : null;
  }

  async exists(threadId: string): Promise<boolean> {
    const row = this.db
      .prepare(`SELECT 1 FROM threads WHERE id = ?`)
      .get(threadId);
    return Boolean(row);
  }

  async list(): Promise<ThreadSummary[]> {
    const rows = this.db
      .prepare(
        `SELECT t.*, (SELECT COUNT(*) FROM runs r WHERE r.thread_id = t.id) AS run_count
         FROM threads t
         ORDER BY t.updated_at DESC`,
      )
      .all() as Array<ThreadRow & { run_count: number }>;

    return rows.map((row) => ({
      id: row.id,
      cwd: row.cwd,
      gitRoot: row.git_root,
      gitBranch: row.git_branch,
      activeProvider: row.active_provider,
      runCount: row.run_count,
      createdAt: row.created_at,
      updatedAt: row.updated_at,
      sessions: this.loadSessionsSync(row.id),
    }));
  }

  async getNextRunOrdinal(threadId: string): Promise<number> {
    const row = this.db
      .prepare(`SELECT COALESCE(MAX(ordinal), 0) AS max_ord FROM runs WHERE thread_id = ?`)
      .get(threadId) as { max_ord: number };
    return row.max_ord + 1;
  }

  async getDeltaRuns(
    threadId: string,
    afterOrdinal: number,
  ): Promise<ThreadRun[]> {
    const runRows = this.db
      .prepare(
        `SELECT * FROM runs
         WHERE thread_id = ?
           AND ordinal > ?
           AND status IN ('completed', 'interrupted')
         ORDER BY ordinal ASC`,
      )
      .all(threadId, afterOrdinal) as RunRow[];
    return this.hydrateRunsSync(runRows);
  }

  async getUnresolvedHandoffs(
    threadId: string,
    toProvider: ProviderKind,
  ): Promise<ContextHandoffRecord[]> {
    const rows = this.db
      .prepare(
        `SELECT * FROM handoffs
         WHERE thread_id = ?
           AND to_provider = ?
           AND delivery_status IN ('pending', 'uncertain')
         ORDER BY target_run_ordinal ASC, created_at ASC`,
      )
      .all(threadId, toProvider) as HandoffRow[];
    return rows.map(mapHandoff);
  }

  async recordPendingHandoff(
    threadId: string,
    h: ContextHandoffRecord,
  ): Promise<void> {
    const now = new Date().toISOString();
    const tx = this.db.transaction(() => {
      this.db
        .prepare(
          `INSERT INTO handoffs (
            id, thread_id, from_providers_json, to_provider, target_run_ordinal,
            covered_from, covered_to, strategy, payload_hash, rendered_context,
            selected_item_ids_json, omitted_items, omitted_item_ids_json, created_at,
            delivery_status, delivery_native_session_id, delivery_attempt_count,
            delivery_updated_at, delivery_confirmed_at, delivery_error
          ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`,
        )
        .run(
          h.id,
          threadId,
          JSON.stringify(h.fromProviders),
          h.toProvider,
          h.targetRunOrdinal,
          h.coveredRunOrdinals.from,
          h.coveredRunOrdinals.to,
          h.strategy,
          h.payloadHash,
          h.renderedContext,
          JSON.stringify(h.selectedItemIds),
          h.omittedItems,
          JSON.stringify(h.omittedItemIds),
          h.createdAt,
          h.delivery.status,
          h.delivery.nativeSessionId,
          h.delivery.attemptCount,
          h.delivery.updatedAt,
          h.delivery.confirmedAt ?? null,
          h.delivery.error ?? null,
        );
      this.db
        .prepare(
          `UPDATE threads SET active_provider = ?, updated_at = ? WHERE id = ?`,
        )
        .run(h.toProvider, now, threadId);
    });
    tx.immediate();
  }

  async recordPendingTurn(input: RecordPendingTurnInput): Promise<void> {
    const now = new Date().toISOString();
    const tx = this.db.transaction(() => {
      if (input.handoff) {
        const h = input.handoff;
        this.db
          .prepare(
            `INSERT INTO handoffs (
              id, thread_id, from_providers_json, to_provider, target_run_ordinal,
              covered_from, covered_to, strategy, payload_hash, rendered_context,
              selected_item_ids_json, omitted_items, omitted_item_ids_json, created_at,
              delivery_status, delivery_native_session_id, delivery_attempt_count,
              delivery_updated_at, delivery_confirmed_at, delivery_error
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`,
          )
          .run(
            h.id,
            h.threadId,
            JSON.stringify(h.fromProviders),
            h.toProvider,
            h.targetRunOrdinal,
            h.coveredRunOrdinals.from,
            h.coveredRunOrdinals.to,
            h.strategy,
            h.payloadHash,
            h.renderedContext,
            JSON.stringify(h.selectedItemIds),
            h.omittedItems,
            JSON.stringify(h.omittedItemIds),
            h.createdAt,
            h.delivery.status,
            h.delivery.nativeSessionId,
            h.delivery.attemptCount,
            h.delivery.updatedAt,
            h.delivery.confirmedAt ?? null,
            h.delivery.error ?? null,
          );
      }

      const r = input.run;
      this.db
        .prepare(
          `INSERT INTO runs (id, thread_id, ordinal, provider, native_session_id, status, prompt, started_at, completed_at, error)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`,
        )
        .run(
          r.id,
          input.threadId,
          r.ordinal,
          r.provider,
          r.nativeSessionId,
          r.status,
          r.prompt,
          r.startedAt,
          r.completedAt,
          r.error ?? null,
        );

      this.db
        .prepare(
          `UPDATE threads SET active_provider = ?, updated_at = ? WHERE id = ?`,
        )
        .run(input.toProvider, now, input.threadId);
    });

    tx.immediate();
  }

  async commitTurnOutcome(
    input: CommitTurnOutcomeInput,
  ): Promise<HandoffThread> {
    const now = new Date().toISOString();
    const tx = this.db.transaction(() => {
      this.db
        .prepare(
          `UPDATE runs
           SET status = ?, completed_at = ?, error = ?, native_session_id = COALESCE(?, native_session_id)
           WHERE id = ?`,
        )
        .run(
          input.status,
          input.completedAt,
          input.error ?? null,
          input.nativeSessionId,
          input.runId,
        );

      this.db
        .prepare(`DELETE FROM run_items WHERE run_id = ?`)
        .run(input.runId);
      const insItem = this.db.prepare(
        `INSERT INTO run_items (
          id, run_id, thread_id, run_ordinal, seq, provider, kind, role,
          text, tool_name, command, exit_code, is_error, timestamp
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`,
      );
      input.items.forEach((item, seq) => {
        insItem.run(
          item.id,
          input.runId,
          input.threadId,
          input.runOrdinal,
          seq,
          item.provider,
          item.kind,
          item.role,
          item.text,
          item.toolName ?? null,
          item.command ?? null,
          item.exitCode ?? null,
          item.isError ? 1 : 0,
          item.timestamp,
        );
      });

      this.db
        .prepare(
          `INSERT INTO provider_sessions (
             thread_id, provider, native_session_id, native_log_path,
             delivered_up_to_ordinal, last_completed_run_ordinal, updated_at
           ) VALUES (?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(thread_id, provider) DO UPDATE SET
             native_session_id = COALESCE(excluded.native_session_id, provider_sessions.native_session_id),
             native_log_path = COALESCE(excluded.native_log_path, provider_sessions.native_log_path),
             delivered_up_to_ordinal = MAX(provider_sessions.delivered_up_to_ordinal, excluded.delivered_up_to_ordinal),
             last_completed_run_ordinal = MAX(provider_sessions.last_completed_run_ordinal, excluded.last_completed_run_ordinal),
             updated_at = excluded.updated_at`,
        )
        .run(
          input.threadId,
          input.provider,
          input.nativeSessionId,
          input.nativeLogPath,
          input.advanceDeliveredUpToOrdinal ?? 0,
          input.advanceLastCompletedOrdinal ?? 0,
          now,
        );

      if (input.handoffUpdate) {
        const hu = input.handoffUpdate;
        this.db
          .prepare(
            `UPDATE handoffs
             SET delivery_status = ?,
                 delivery_native_session_id = COALESCE(?, delivery_native_session_id),
                 delivery_confirmed_at = COALESCE(?, delivery_confirmed_at),
                 delivery_updated_at = ?,
                 delivery_error = ?
             WHERE id = ? AND thread_id = ?`,
          )
          .run(
            hu.status,
            hu.nativeSessionId,
            hu.confirmedAt ?? null,
            now,
            hu.error ?? null,
            hu.handoffId,
            input.threadId,
          );
      }

      this.db
        .prepare(`UPDATE threads SET updated_at = ? WHERE id = ?`)
        .run(now, input.threadId);
    });

    tx.immediate();
    return this.loadSync(input.threadId);
  }

  async updateHandoffDelivery(
    input: UpdateHandoffDeliveryInput,
  ): Promise<HandoffThread> {
    const now = new Date().toISOString();
    const tx = this.db.transaction(() => {
      const hRow = this.db
        .prepare(
          `SELECT to_provider, covered_to FROM handoffs WHERE id = ? AND thread_id = ?`,
        )
        .get(input.handoffId, input.threadId) as
        | { to_provider: ProviderKind; covered_to: number }
        | undefined;
      if (!hRow) {
        throw new Error(
          `Handoff ${input.handoffId} not found in thread ${input.threadId}`,
        );
      }

      this.db
        .prepare(
          `UPDATE handoffs
           SET delivery_status = ?,
               delivery_confirmed_at = COALESCE(?, delivery_confirmed_at),
               delivery_updated_at = ?,
               delivery_error = ?
           WHERE id = ? AND thread_id = ?`,
        )
        .run(
          input.status,
          input.confirmedAt ?? null,
          now,
          input.error ?? null,
          input.handoffId,
          input.threadId,
        );

      const advance =
        input.advanceDeliveredUpToOrdinal ??
        (input.status === "delivered" ? hRow.covered_to : 0);
      if (advance > 0) {
        this.db
          .prepare(
            `INSERT INTO provider_sessions (
               thread_id, provider, delivered_up_to_ordinal, last_completed_run_ordinal, updated_at
             ) VALUES (?, ?, ?, 0, ?)
             ON CONFLICT(thread_id, provider) DO UPDATE SET
               delivered_up_to_ordinal = MAX(provider_sessions.delivered_up_to_ordinal, excluded.delivered_up_to_ordinal),
               updated_at = excluded.updated_at`,
          )
          .run(input.threadId, hRow.to_provider, advance, now);
      }

      this.db
        .prepare(`UPDATE threads SET updated_at = ? WHERE id = ?`)
        .run(now, input.threadId);
    });

    tx.immediate();
    return this.loadSync(input.threadId);
  }

  async importRuns(
    input: ImportRunsInput,
  ): Promise<{ thread: HandoffThread; importedRuns: number }> {
    const now = new Date().toISOString();
    let importedCount = 0;

    const tx = this.db.transaction(() => {
      const existing = this.db
        .prepare(`SELECT id FROM runs WHERE thread_id = ?`)
        .all(input.threadId) as Array<{ id: string }>;
      const existingIds = new Set(existing.map((r) => r.id));

      let nextOrd =
        (
          this.db
            .prepare(
              `SELECT COALESCE(MAX(ordinal), 0) AS max_ord FROM runs WHERE thread_id = ?`,
            )
            .get(input.threadId) as { max_ord: number }
        ).max_ord + 1;

      const insRun = this.db.prepare(
        `INSERT INTO runs (id, thread_id, ordinal, provider, native_session_id, status, prompt, started_at, completed_at, error)
         VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`,
      );
      const insItem = this.db.prepare(
        `INSERT INTO run_items (
          id, run_id, thread_id, run_ordinal, seq, provider, kind, role,
          text, tool_name, command, exit_code, is_error, timestamp
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`,
      );

      let maxImportedOrd = 0;
      let detectedSessionId = input.nativeSessionId ?? null;

      for (const run of input.runs) {
        if (existingIds.has(run.id)) continue;
        const ord = nextOrd++;
        const sid = input.nativeSessionId ?? run.nativeSessionId ?? null;
        if (!detectedSessionId && sid) detectedSessionId = sid;

        insRun.run(
          run.id,
          input.threadId,
          ord,
          input.provider,
          sid,
          run.status,
          run.prompt,
          run.startedAt,
          run.completedAt,
          run.error ?? null,
        );
        run.items.forEach((item, seq) => {
          insItem.run(
            item.id,
            run.id,
            input.threadId,
            ord,
            seq,
            input.provider,
            item.kind,
            item.role,
            item.text,
            item.toolName ?? null,
            item.command ?? null,
            item.exitCode ?? null,
            item.isError ? 1 : 0,
            item.timestamp,
          );
        });
        maxImportedOrd = ord;
        importedCount++;
      }

      this.db
        .prepare(
          `INSERT INTO provider_sessions (
             thread_id, provider, native_session_id, native_log_path, hc_terminal,
             delivered_up_to_ordinal, last_completed_run_ordinal, updated_at
           ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(thread_id, provider) DO UPDATE SET
             native_session_id = COALESCE(excluded.native_session_id, provider_sessions.native_session_id),
             native_log_path = COALESCE(excluded.native_log_path, provider_sessions.native_log_path),
             hc_terminal = COALESCE(excluded.hc_terminal, provider_sessions.hc_terminal),
             delivered_up_to_ordinal = MAX(provider_sessions.delivered_up_to_ordinal, excluded.delivered_up_to_ordinal),
             last_completed_run_ordinal = MAX(provider_sessions.last_completed_run_ordinal, excluded.last_completed_run_ordinal),
             updated_at = excluded.updated_at`,
        )
        .run(
          input.threadId,
          input.provider,
          detectedSessionId,
          input.nativeLogPath || null,
          input.hcTerminal ?? null,
          maxImportedOrd,
          maxImportedOrd,
          now,
        );

      this.db
        .prepare(
          `UPDATE threads SET active_provider = ?, updated_at = ? WHERE id = ?`,
        )
        .run(input.provider, now, input.threadId);
    });

    tx.immediate();
    return {
      thread: this.loadSync(input.threadId),
      importedRuns: importedCount,
    };
  }

  async setActiveProvider(
    threadId: string,
    provider: ProviderKind,
  ): Promise<HandoffThread> {
    const now = new Date().toISOString();
    const res = this.db
      .prepare(
        `UPDATE threads SET active_provider = ?, updated_at = ? WHERE id = ?`,
      )
      .run(provider, now, threadId);
    if (res.changes === 0) throw new Error(`Thread not found: ${threadId}`);
    return this.loadSync(threadId);
  }

  async setHcTerminal(
    threadId: string,
    provider: ProviderKind,
    hcTerminal: string,
  ): Promise<HandoffThread> {
    const now = new Date().toISOString();
    this.db
      .prepare(
        `INSERT INTO provider_sessions (thread_id, provider, hc_terminal, delivered_up_to_ordinal, last_completed_run_ordinal, updated_at)
         VALUES (?, ?, ?, 0, 0, ?)
         ON CONFLICT(thread_id, provider) DO UPDATE SET
           hc_terminal = excluded.hc_terminal,
           updated_at = excluded.updated_at`,
      )
      .run(threadId, provider, hcTerminal, now);
    this.db
      .prepare(`UPDATE threads SET updated_at = ? WHERE id = ?`)
      .run(now, threadId);
    return this.loadSync(threadId);
  }

  async setParent(
    threadId: string,
    parentTerminal: string | null,
    parentProvider?: ProviderKind | null,
  ): Promise<HandoffThread> {
    const now = new Date().toISOString();
    const res = this.db
      .prepare(
        `UPDATE threads
         SET parent_terminal = ?,
             parent_provider = ?,
             updated_at = ?
         WHERE id = ?`,
      )
      .run(parentTerminal, parentProvider ?? null, now, threadId);
    if (res.changes === 0) throw new Error(`Thread not found: ${threadId}`);
    return this.loadSync(threadId);
  }
}

/** Backwards-compatible alias pointing to the default SQLite WAL store. */
export { SqliteThreadStore as ThreadStore };
