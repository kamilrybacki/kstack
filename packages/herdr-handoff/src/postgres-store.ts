import { randomUUID } from "node:crypto";
import { resolve } from "node:path";
import { Pool, type PoolClient, type QueryResult, type QueryResultRow } from "pg";
import {
  detectWorktreeInfo,
  type CommitTurnOutcomeInput,
  type CreateThreadInput,
  type ImportRunsInput,
  type RecordPendingTurnInput,
  type ThreadStoreBackend,
  type ThreadSummary,
  type UpdateHandoffDeliveryInput,
} from "./store.js";
import type {
  ContextHandoffRecord,
  DeliveryStatus,
  HandoffStrategy,
  HandoffThread,
  ProviderKind,
  ProviderSessionState,
  RunStatus,
  StructuredItem,
  StructuredItemKind,
  ThreadRun,
} from "./types.js";

export interface PgQueryable {
  query<R extends QueryResultRow = QueryResultRow>(
    text: string,
    params?: unknown[],
  ): Promise<QueryResult<R>>;
}

export interface PgClientLike extends PgQueryable {
  release(): void;
}

export interface PgPoolLike extends PgQueryable {
  connect(): Promise<PgClientLike>;
  end(): Promise<void>;
}

export interface PostgresThreadStoreOptions {
  connectionString?: string;
  /** PostgreSQL schema name (default: "herdr_handoff") so it safely shares any existing DB. */
  schema?: string;
  /** Optional custom/mock pool (used in tests or shared app pools). */
  pool?: PgPoolLike;
}

function assertValidIdentifier(name: string, label: string): void {
  if (!/^[a-zA-Z_][a-zA-Z0-9_]*$/.test(name)) {
    throw new Error(`Invalid ${label}: ${name}`);
  }
}

function buildSchemaSql(schema: string): string {
  return `
CREATE SCHEMA IF NOT EXISTS ${schema};

CREATE TABLE IF NOT EXISTS ${schema}.threads (
  id TEXT PRIMARY KEY,
  version INTEGER NOT NULL DEFAULT 1,
  cwd TEXT NOT NULL,
  git_root TEXT,
  git_branch TEXT,
  active_provider TEXT NOT NULL,
  parent_terminal TEXT,
  parent_provider TEXT,
  created_at TIMESTAMPTZ NOT NULL,
  updated_at TIMESTAMPTZ NOT NULL
);

ALTER TABLE ${schema}.threads ADD COLUMN IF NOT EXISTS parent_terminal TEXT;
ALTER TABLE ${schema}.threads ADD COLUMN IF NOT EXISTS parent_provider TEXT;

CREATE TABLE IF NOT EXISTS ${schema}.provider_sessions (
  thread_id TEXT NOT NULL REFERENCES ${schema}.threads(id) ON DELETE CASCADE,
  provider TEXT NOT NULL,
  native_session_id TEXT,
  native_log_path TEXT,
  hc_terminal TEXT,
  delivered_up_to_ordinal INTEGER NOT NULL DEFAULT 0,
  last_completed_run_ordinal INTEGER NOT NULL DEFAULT 0,
  updated_at TIMESTAMPTZ,
  PRIMARY KEY (thread_id, provider)
);

CREATE TABLE IF NOT EXISTS ${schema}.runs (
  id TEXT PRIMARY KEY,
  thread_id TEXT NOT NULL REFERENCES ${schema}.threads(id) ON DELETE CASCADE,
  ordinal INTEGER NOT NULL,
  provider TEXT NOT NULL,
  native_session_id TEXT,
  status TEXT NOT NULL,
  prompt TEXT NOT NULL,
  started_at TIMESTAMPTZ NOT NULL,
  completed_at TIMESTAMPTZ,
  error TEXT,
  UNIQUE (thread_id, ordinal)
);

CREATE TABLE IF NOT EXISTS ${schema}.run_items (
  id TEXT NOT NULL,
  run_id TEXT NOT NULL REFERENCES ${schema}.runs(id) ON DELETE CASCADE,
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
  is_error BOOLEAN NOT NULL DEFAULT FALSE,
  timestamp TIMESTAMPTZ NOT NULL,
  PRIMARY KEY (run_id, seq)
);

CREATE TABLE IF NOT EXISTS ${schema}.handoffs (
  id TEXT PRIMARY KEY,
  thread_id TEXT NOT NULL REFERENCES ${schema}.threads(id) ON DELETE CASCADE,
  from_providers_json JSONB NOT NULL,
  to_provider TEXT NOT NULL,
  target_run_ordinal INTEGER NOT NULL,
  covered_from INTEGER NOT NULL,
  covered_to INTEGER NOT NULL,
  strategy TEXT NOT NULL,
  payload_hash TEXT NOT NULL,
  rendered_context TEXT NOT NULL,
  selected_item_ids_json JSONB NOT NULL,
  omitted_items INTEGER NOT NULL DEFAULT 0,
  omitted_item_ids_json JSONB NOT NULL,
  created_at TIMESTAMPTZ NOT NULL,
  delivery_status TEXT NOT NULL,
  delivery_native_session_id TEXT,
  delivery_attempt_count INTEGER NOT NULL DEFAULT 0,
  delivery_updated_at TIMESTAMPTZ NOT NULL,
  delivery_confirmed_at TIMESTAMPTZ,
  delivery_error TEXT
);

CREATE INDEX IF NOT EXISTS idx_herdr_runs_thread_ordinal
  ON ${schema}.runs (thread_id, ordinal);

CREATE INDEX IF NOT EXISTS idx_herdr_items_thread_ordinal_seq
  ON ${schema}.run_items (thread_id, run_ordinal, seq);

CREATE INDEX IF NOT EXISTS idx_herdr_handoffs_unresolved
  ON ${schema}.handoffs (thread_id, to_provider, delivery_status);
`;
}

function toIso(val: unknown): string {
  if (val instanceof Date) return val.toISOString();
  return String(val);
}

function toIsoOrNull(val: unknown): string | null {
  if (val === null || val === undefined) return null;
  return toIso(val);
}

function parseJsonArray(val: unknown): string[] {
  if (Array.isArray(val)) return val.map(String);
  if (typeof val === "string") return JSON.parse(val) as string[];
  return [];
}

function mapSession(row: QueryResultRow): ProviderSessionState {
  return {
    provider: row.provider as ProviderKind,
    nativeSessionId: (row.native_session_id as string | null) ?? null,
    nativeLogPath: (row.native_log_path as string | null) ?? null,
    hcTerminal: (row.hc_terminal as string | null) ?? null,
    deliveredUpToOrdinal: Number(row.delivered_up_to_ordinal ?? 0),
    lastCompletedRunOrdinal: Number(row.last_completed_run_ordinal ?? 0),
    updatedAt: toIsoOrNull(row.updated_at),
  };
}

function mapItem(row: QueryResultRow): StructuredItem {
  return {
    id: String(row.id),
    runOrdinal: Number(row.run_ordinal),
    provider: row.provider as ProviderKind,
    kind: row.kind as StructuredItemKind,
    role: row.role as "user" | "assistant" | "tool" | "system",
    text: String(row.text),
    ...(row.tool_name !== null && row.tool_name !== undefined
      ? { toolName: String(row.tool_name) }
      : {}),
    ...(row.command !== null && row.command !== undefined
      ? { command: String(row.command) }
      : {}),
    ...(row.exit_code !== null && row.exit_code !== undefined
      ? { exitCode: Number(row.exit_code) }
      : {}),
    ...(row.is_error ? { isError: true } : {}),
    timestamp: toIso(row.timestamp),
  };
}

function mapHandoff(row: QueryResultRow): ContextHandoffRecord {
  return {
    id: String(row.id),
    threadId: String(row.thread_id),
    fromProviders: parseJsonArray(row.from_providers_json) as ProviderKind[],
    toProvider: row.to_provider as ProviderKind,
    targetRunOrdinal: Number(row.target_run_ordinal),
    coveredRunOrdinals: {
      from: Number(row.covered_from),
      to: Number(row.covered_to),
    },
    strategy: row.strategy as HandoffStrategy,
    payloadHash: String(row.payload_hash),
    renderedContext: String(row.rendered_context),
    selectedItemIds: parseJsonArray(row.selected_item_ids_json),
    omittedItems: Number(row.omitted_items ?? 0),
    omittedItemIds: parseJsonArray(row.omitted_item_ids_json),
    createdAt: toIso(row.created_at),
    delivery: {
      status: row.delivery_status as DeliveryStatus,
      nativeSessionId:
        (row.delivery_native_session_id as string | null) ?? null,
      attemptCount: Number(row.delivery_attempt_count ?? 0),
      updatedAt: toIso(row.delivery_updated_at),
      ...(row.delivery_confirmed_at
        ? { confirmedAt: toIso(row.delivery_confirmed_at) }
        : {}),
      ...(row.delivery_error ? { error: String(row.delivery_error) } : {}),
    },
  };
}

/**
 * Multi-host PostgreSQL store backend for `herdr-handoff`.
 * Allows agents on both homelab host and a laptop to share logical threads,
 * per-session cursors, and delta handoffs concurrently with ACID transactions
 * and row-level locking (`SELECT ... FOR UPDATE`), without needing an extra HTTP daemon.
 */
export class PostgresThreadStore implements ThreadStoreBackend {
  private readonly pool: PgPoolLike;
  private readonly ownsPool: boolean;
  public readonly schema: string;
  private schemaReady: Promise<void> | null = null;

  constructor(opts: PostgresThreadStoreOptions) {
    this.schema =
      opts.schema ?? process.env.HERDR_HANDOFF_PG_SCHEMA ?? "herdr_handoff";
    assertValidIdentifier(this.schema, "PostgreSQL schema");

    if (opts.pool) {
      this.pool = opts.pool;
      this.ownsPool = false;
    } else {
      const connectionString =
        opts.connectionString ?? process.env.HERDR_HANDOFF_DATABASE_URL;
      if (!connectionString) {
        throw new Error(
          "PostgresThreadStore requires connectionString or HERDR_HANDOFF_DATABASE_URL",
        );
      }
      this.pool = new Pool({ connectionString }) as unknown as PgPoolLike;
      this.ownsPool = true;
    }
  }

  async ensureSchema(): Promise<void> {
    if (!this.schemaReady) {
      this.schemaReady = this.pool
        .query(buildSchemaSql(this.schema))
        .then(() => undefined)
        .catch((err) => {
          this.schemaReady = null;
          throw err;
        });
    }
    return this.schemaReady;
  }

  async close(): Promise<void> {
    if (this.ownsPool) {
      await this.pool.end();
    }
  }

  private assertValidId(threadId: string): void {
    if (!/^[a-zA-Z0-9._-]+$/.test(threadId)) {
      throw new Error(`Invalid thread ID: ${threadId}`);
    }
  }

  private async withTx<T>(fn: (client: PgClientLike) => Promise<T>): Promise<T> {
    await this.ensureSchema();
    const client = await this.pool.connect();
    try {
      await client.query("BEGIN");
      const result = await fn(client);
      await client.query("COMMIT");
      return result;
    } catch (err) {
      try {
        await client.query("ROLLBACK");
      } catch {
        // ignore rollback failure
      }
      throw err;
    } finally {
      client.release();
    }
  }

  private async loadSessions(
    q: PgQueryable,
    threadId: string,
  ): Promise<Record<ProviderKind, ProviderSessionState>> {
    const res = await q.query(
      `SELECT * FROM ${this.schema}.provider_sessions WHERE thread_id = $1`,
      [threadId],
    );
    const map: Record<ProviderKind, ProviderSessionState> = {};
    for (const row of res.rows) {
      const s = mapSession(row);
      map[s.provider] = s;
    }
    return map;
  }

  private async hydrateRuns(
    q: PgQueryable,
    runRows: QueryResultRow[],
  ): Promise<ThreadRun[]> {
    if (runRows.length === 0) return [];
    const runIds = runRows.map((r) => String(r.id));
    const itemRes = await q.query(
      `SELECT * FROM ${this.schema}.run_items
       WHERE run_id = ANY($1::text[])
       ORDER BY run_ordinal ASC, seq ASC`,
      [runIds],
    );
    const byRun = new Map<string, StructuredItem[]>();
    for (const row of itemRes.rows) {
      const rid = String(row.run_id);
      const list = byRun.get(rid) ?? [];
      list.push(mapItem(row));
      byRun.set(rid, list);
    }

    return runRows.map((r) => {
      const id = String(r.id);
      return {
        id,
        ordinal: Number(r.ordinal),
        provider: r.provider as ProviderKind,
        nativeSessionId: (r.native_session_id as string | null) ?? null,
        status: r.status as RunStatus,
        prompt: String(r.prompt),
        items: byRun.get(id) ?? [],
        startedAt: toIso(r.started_at),
        completedAt: toIsoOrNull(r.completed_at),
        ...(r.error ? { error: String(r.error) } : {}),
      };
    });
  }

  private async loadWith(
    q: PgQueryable,
    threadId: string,
  ): Promise<HandoffThread> {
    const res = await q.query(
      `SELECT * FROM ${this.schema}.threads WHERE id = $1`,
      [threadId],
    );
    const row = res.rows[0];
    if (!row) {
      throw new Error(`Thread not found: ${threadId}`);
    }
    const sessions = await this.loadSessions(q, threadId);
    const runRes = await q.query(
      `SELECT * FROM ${this.schema}.runs WHERE thread_id = $1 ORDER BY ordinal ASC`,
      [threadId],
    );
    const runs = await this.hydrateRuns(q, runRes.rows);
    const hRes = await q.query(
      `SELECT * FROM ${this.schema}.handoffs
       WHERE thread_id = $1
       ORDER BY target_run_ordinal ASC, created_at ASC`,
      [threadId],
    );

    return {
      version: 1,
      id: String(row.id),
      cwd: String(row.cwd),
      gitRoot: (row.git_root as string | null) ?? null,
      gitBranch: (row.git_branch as string | null) ?? null,
      activeProvider: row.active_provider as ProviderKind,
      parentTerminal: (row.parent_terminal as string | null) ?? null,
      parentProvider: (row.parent_provider as ProviderKind | null) ?? null,
      createdAt: toIso(row.created_at),
      updatedAt: toIso(row.updated_at),
      sessions,
      runs,
      handoffs: hRes.rows.map(mapHandoff),
    };
  }

  async create(input: CreateThreadInput): Promise<HandoffThread> {
    const id = input.id ?? `thr_${randomUUID().slice(0, 12)}`;
    this.assertValidId(id);
    const now = new Date().toISOString();
    const wt = detectWorktreeInfo(input.cwd);
    const initialProvider = input.initialProvider ?? "claude";

    return this.withTx(async (client) => {
      const existing = await client.query(
        `SELECT id FROM ${this.schema}.threads WHERE id = $1`,
        [id],
      );
      if (existing.rows.length > 0) {
        throw new Error(`Thread already exists: ${id}`);
      }
      await client.query(
        `INSERT INTO ${this.schema}.threads
          (id, version, cwd, git_root, git_branch, active_provider, parent_terminal, parent_provider, created_at, updated_at)
         VALUES ($1, 1, $2, $3, $4, $5, $6, $7, $8, $9)`,
        [
          id,
          wt.cwd,
          wt.gitRoot,
          wt.gitBranch,
          initialProvider,
          input.parentTerminal ?? null,
          input.parentProvider ?? null,
          now,
          now,
        ],
      );
      await client.query(
        `INSERT INTO ${this.schema}.provider_sessions
          (thread_id, provider, delivered_up_to_ordinal, last_completed_run_ordinal)
         VALUES ($1, $2, 0, 0)
         ON CONFLICT (thread_id, provider) DO NOTHING`,
        [id, initialProvider],
      );
      return this.loadWith(client, id);
    });
  }

  async load(threadId: string): Promise<HandoffThread> {
    await this.ensureSchema();
    return this.loadWith(this.pool, threadId);
  }

  async findByCwd(cwd: string): Promise<HandoffThread | null> {
    await this.ensureSchema();
    const absCwd = resolve(cwd);
    const res = await this.pool.query(
      `SELECT id FROM ${this.schema}.threads WHERE cwd = $1 ORDER BY updated_at DESC LIMIT 1`,
      [absCwd],
    );
    const row = res.rows[0];
    return row ? this.loadWith(this.pool, String(row.id)) : null;
  }

  async exists(threadId: string): Promise<boolean> {
    await this.ensureSchema();
    const res = await this.pool.query(
      `SELECT 1 FROM ${this.schema}.threads WHERE id = $1`,
      [threadId],
    );
    return res.rows.length > 0;
  }

  async list(): Promise<ThreadSummary[]> {
    await this.ensureSchema();
    const res = await this.pool.query(
      `SELECT t.*,
              (SELECT COUNT(*)::int FROM ${this.schema}.runs r WHERE r.thread_id = t.id) AS run_count
       FROM ${this.schema}.threads t
       ORDER BY t.updated_at DESC`,
    );
    const summaries: ThreadSummary[] = [];
    for (const row of res.rows) {
      const id = String(row.id);
      const sessions = await this.loadSessions(this.pool, id);
      summaries.push({
        id,
        cwd: String(row.cwd),
        gitRoot: (row.git_root as string | null) ?? null,
        gitBranch: (row.git_branch as string | null) ?? null,
        activeProvider: row.active_provider as ProviderKind,
        runCount: Number(row.run_count ?? 0),
        createdAt: toIso(row.created_at),
        updatedAt: toIso(row.updated_at),
        sessions,
      });
    }
    return summaries;
  }

  async getNextRunOrdinal(threadId: string): Promise<number> {
    await this.ensureSchema();
    const res = await this.pool.query(
      `SELECT COALESCE(MAX(ordinal), 0)::int AS max_ord
       FROM ${this.schema}.runs
       WHERE thread_id = $1`,
      [threadId],
    );
    return Number(res.rows[0]?.max_ord ?? 0) + 1;
  }

  async getDeltaRuns(
    threadId: string,
    afterOrdinal: number,
  ): Promise<ThreadRun[]> {
    await this.ensureSchema();
    const runRes = await this.pool.query(
      `SELECT * FROM ${this.schema}.runs
       WHERE thread_id = $1
         AND ordinal > $2
         AND status IN ('completed', 'interrupted')
       ORDER BY ordinal ASC`,
      [threadId, afterOrdinal],
    );
    return this.hydrateRuns(this.pool, runRes.rows);
  }

  async getUnresolvedHandoffs(
    threadId: string,
    toProvider: ProviderKind,
  ): Promise<ContextHandoffRecord[]> {
    await this.ensureSchema();
    const res = await this.pool.query(
      `SELECT * FROM ${this.schema}.handoffs
       WHERE thread_id = $1
         AND to_provider = $2
         AND delivery_status IN ('pending', 'uncertain')
       ORDER BY target_run_ordinal ASC, created_at ASC`,
      [threadId, toProvider],
    );
    return res.rows.map(mapHandoff);
  }

  async recordPendingHandoff(
    threadId: string,
    h: ContextHandoffRecord,
  ): Promise<void> {
    const now = new Date().toISOString();
    await this.withTx(async (client) => {
      await client.query(
        `SELECT id FROM ${this.schema}.threads WHERE id = $1 FOR UPDATE`,
        [threadId],
      );
      await client.query(
        `INSERT INTO ${this.schema}.handoffs (
          id, thread_id, from_providers_json, to_provider, target_run_ordinal,
          covered_from, covered_to, strategy, payload_hash, rendered_context,
          selected_item_ids_json, omitted_items, omitted_item_ids_json, created_at,
          delivery_status, delivery_native_session_id, delivery_attempt_count,
          delivery_updated_at, delivery_confirmed_at, delivery_error
        ) VALUES (
          $1, $2, $3::jsonb, $4, $5,
          $6, $7, $8, $9, $10,
          $11::jsonb, $12, $13::jsonb, $14,
          $15, $16, $17,
          $18, $19, $20
        )`,
        [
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
        ],
      );
      await client.query(
        `UPDATE ${this.schema}.threads SET active_provider = $1, updated_at = $2 WHERE id = $3`,
        [h.toProvider, now, threadId],
      );
    });
  }

  async recordPendingTurn(input: RecordPendingTurnInput): Promise<void> {
    const now = new Date().toISOString();
    await this.withTx(async (client) => {
      // Lock thread row to prevent concurrent ordinal/handoff races across hosts
      await client.query(
        `SELECT id FROM ${this.schema}.threads WHERE id = $1 FOR UPDATE`,
        [input.threadId],
      );

      if (input.handoff) {
        const h = input.handoff;
        await client.query(
          `INSERT INTO ${this.schema}.handoffs (
            id, thread_id, from_providers_json, to_provider, target_run_ordinal,
            covered_from, covered_to, strategy, payload_hash, rendered_context,
            selected_item_ids_json, omitted_items, omitted_item_ids_json, created_at,
            delivery_status, delivery_native_session_id, delivery_attempt_count,
            delivery_updated_at, delivery_confirmed_at, delivery_error
          ) VALUES (
            $1, $2, $3::jsonb, $4, $5,
            $6, $7, $8, $9, $10,
            $11::jsonb, $12, $13::jsonb, $14,
            $15, $16, $17,
            $18, $19, $20
          )`,
          [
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
          ],
        );
      }

      const r = input.run;
      await client.query(
        `INSERT INTO ${this.schema}.runs
          (id, thread_id, ordinal, provider, native_session_id, status, prompt, started_at, completed_at, error)
         VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10)`,
        [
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
        ],
      );

      await client.query(
        `UPDATE ${this.schema}.threads SET active_provider = $1, updated_at = $2 WHERE id = $3`,
        [input.toProvider, now, input.threadId],
      );
    });
  }

  async commitTurnOutcome(
    input: CommitTurnOutcomeInput,
  ): Promise<HandoffThread> {
    const now = new Date().toISOString();
    return this.withTx(async (client) => {
      await client.query(
        `SELECT id FROM ${this.schema}.threads WHERE id = $1 FOR UPDATE`,
        [input.threadId],
      );

      await client.query(
        `UPDATE ${this.schema}.runs
         SET status = $1,
             completed_at = $2,
             error = $3,
             native_session_id = COALESCE($4, native_session_id)
         WHERE id = $5`,
        [
          input.status,
          input.completedAt,
          input.error ?? null,
          input.nativeSessionId,
          input.runId,
        ],
      );

      await client.query(
        `DELETE FROM ${this.schema}.run_items WHERE run_id = $1`,
        [input.runId],
      );

      for (let seq = 0; seq < input.items.length; seq++) {
        const item = input.items[seq]!;
        await client.query(
          `INSERT INTO ${this.schema}.run_items (
            id, run_id, thread_id, run_ordinal, seq, provider, kind, role,
            text, tool_name, command, exit_code, is_error, timestamp
          ) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14)`,
          [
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
            Boolean(item.isError),
            item.timestamp,
          ],
        );
      }

      await client.query(
        `INSERT INTO ${this.schema}.provider_sessions (
           thread_id, provider, native_session_id, native_log_path,
           delivered_up_to_ordinal, last_completed_run_ordinal, updated_at
         ) VALUES ($1, $2, $3, $4, $5, $6, $7)
         ON CONFLICT (thread_id, provider) DO UPDATE SET
           native_session_id = COALESCE(EXCLUDED.native_session_id, ${this.schema}.provider_sessions.native_session_id),
           native_log_path = COALESCE(EXCLUDED.native_log_path, ${this.schema}.provider_sessions.native_log_path),
           delivered_up_to_ordinal = GREATEST(${this.schema}.provider_sessions.delivered_up_to_ordinal, EXCLUDED.delivered_up_to_ordinal),
           last_completed_run_ordinal = GREATEST(${this.schema}.provider_sessions.last_completed_run_ordinal, EXCLUDED.last_completed_run_ordinal),
           updated_at = EXCLUDED.updated_at`,
        [
          input.threadId,
          input.provider,
          input.nativeSessionId,
          input.nativeLogPath,
          input.advanceDeliveredUpToOrdinal ?? 0,
          input.advanceLastCompletedOrdinal ?? 0,
          now,
        ],
      );

      if (input.handoffUpdate) {
        const hu = input.handoffUpdate;
        await client.query(
          `UPDATE ${this.schema}.handoffs
           SET delivery_status = $1,
               delivery_native_session_id = COALESCE($2, delivery_native_session_id),
               delivery_confirmed_at = COALESCE($3, delivery_confirmed_at),
               delivery_updated_at = $4,
               delivery_error = $5
           WHERE id = $6 AND thread_id = $7`,
          [
            hu.status,
            hu.nativeSessionId,
            hu.confirmedAt ?? null,
            now,
            hu.error ?? null,
            hu.handoffId,
            input.threadId,
          ],
        );
      }

      await client.query(
        `UPDATE ${this.schema}.threads SET updated_at = $1 WHERE id = $2`,
        [now, input.threadId],
      );

      return this.loadWith(client, input.threadId);
    });
  }

  async updateHandoffDelivery(
    input: UpdateHandoffDeliveryInput,
  ): Promise<HandoffThread> {
    const now = new Date().toISOString();
    return this.withTx(async (client) => {
      await client.query(
        `SELECT id FROM ${this.schema}.threads WHERE id = $1 FOR UPDATE`,
        [input.threadId],
      );

      const hRes = await client.query(
        `SELECT to_provider, covered_to FROM ${this.schema}.handoffs
         WHERE id = $1 AND thread_id = $2`,
        [input.handoffId, input.threadId],
      );
      const hRow = hRes.rows[0];
      if (!hRow) {
        throw new Error(
          `Handoff ${input.handoffId} not found in thread ${input.threadId}`,
        );
      }

      await client.query(
        `UPDATE ${this.schema}.handoffs
         SET delivery_status = $1,
             delivery_confirmed_at = COALESCE($2, delivery_confirmed_at),
             delivery_updated_at = $3,
             delivery_error = $4
         WHERE id = $5 AND thread_id = $6`,
        [
          input.status,
          input.confirmedAt ?? null,
          now,
          input.error ?? null,
          input.handoffId,
          input.threadId,
        ],
      );

      const advance =
        input.advanceDeliveredUpToOrdinal ??
        (input.status === "delivered" ? Number(hRow.covered_to) : 0);
      if (advance > 0) {
        await client.query(
          `INSERT INTO ${this.schema}.provider_sessions (
             thread_id, provider, delivered_up_to_ordinal, last_completed_run_ordinal, updated_at
           ) VALUES ($1, $2, $3, 0, $4)
           ON CONFLICT (thread_id, provider) DO UPDATE SET
             delivered_up_to_ordinal = GREATEST(${this.schema}.provider_sessions.delivered_up_to_ordinal, EXCLUDED.delivered_up_to_ordinal),
             updated_at = EXCLUDED.updated_at`,
          [input.threadId, String(hRow.to_provider), advance, now],
        );
      }

      await client.query(
        `UPDATE ${this.schema}.threads SET updated_at = $1 WHERE id = $2`,
        [now, input.threadId],
      );

      return this.loadWith(client, input.threadId);
    });
  }

  async importRuns(
    input: ImportRunsInput,
  ): Promise<{ thread: HandoffThread; importedRuns: number }> {
    const now = new Date().toISOString();
    return this.withTx(async (client) => {
      await client.query(
        `SELECT id FROM ${this.schema}.threads WHERE id = $1 FOR UPDATE`,
        [input.threadId],
      );

      const existingRes = await client.query(
        `SELECT id FROM ${this.schema}.runs WHERE thread_id = $1`,
        [input.threadId],
      );
      const existingIds = new Set(existingRes.rows.map((r) => String(r.id)));

      const maxRes = await client.query(
        `SELECT COALESCE(MAX(ordinal), 0)::int AS max_ord
         FROM ${this.schema}.runs WHERE thread_id = $1`,
        [input.threadId],
      );
      let nextOrd = Number(maxRes.rows[0]?.max_ord ?? 0) + 1;
      let maxImportedOrd = 0;
      let importedCount = 0;
      let detectedSessionId = input.nativeSessionId ?? null;

      for (const run of input.runs) {
        if (existingIds.has(run.id)) continue;
        const ord = nextOrd++;
        const sid = input.nativeSessionId ?? run.nativeSessionId ?? null;
        if (!detectedSessionId && sid) detectedSessionId = sid;

        await client.query(
          `INSERT INTO ${this.schema}.runs
            (id, thread_id, ordinal, provider, native_session_id, status, prompt, started_at, completed_at, error)
           VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10)`,
          [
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
          ],
        );

        for (let seq = 0; seq < run.items.length; seq++) {
          const item = run.items[seq]!;
          await client.query(
            `INSERT INTO ${this.schema}.run_items (
              id, run_id, thread_id, run_ordinal, seq, provider, kind, role,
              text, tool_name, command, exit_code, is_error, timestamp
            ) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14)`,
            [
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
              Boolean(item.isError),
              item.timestamp,
            ],
          );
        }

        maxImportedOrd = ord;
        importedCount++;
      }

      await client.query(
        `INSERT INTO ${this.schema}.provider_sessions (
           thread_id, provider, native_session_id, native_log_path, hc_terminal,
           delivered_up_to_ordinal, last_completed_run_ordinal, updated_at
         ) VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
         ON CONFLICT (thread_id, provider) DO UPDATE SET
           native_session_id = COALESCE(EXCLUDED.native_session_id, ${this.schema}.provider_sessions.native_session_id),
           native_log_path = COALESCE(EXCLUDED.native_log_path, ${this.schema}.provider_sessions.native_log_path),
           hc_terminal = COALESCE(EXCLUDED.hc_terminal, ${this.schema}.provider_sessions.hc_terminal),
           delivered_up_to_ordinal = GREATEST(${this.schema}.provider_sessions.delivered_up_to_ordinal, EXCLUDED.delivered_up_to_ordinal),
           last_completed_run_ordinal = GREATEST(${this.schema}.provider_sessions.last_completed_run_ordinal, EXCLUDED.last_completed_run_ordinal),
           updated_at = EXCLUDED.updated_at`,
        [
          input.threadId,
          input.provider,
          detectedSessionId,
          input.nativeLogPath || null,
          input.hcTerminal ?? null,
          maxImportedOrd,
          maxImportedOrd,
          now,
        ],
      );

      await client.query(
        `UPDATE ${this.schema}.threads SET active_provider = $1, updated_at = $2 WHERE id = $3`,
        [input.provider, now, input.threadId],
      );

      return {
        thread: await this.loadWith(client, input.threadId),
        importedRuns: importedCount,
      };
    });
  }

  async setActiveProvider(
    threadId: string,
    provider: ProviderKind,
  ): Promise<HandoffThread> {
    const now = new Date().toISOString();
    return this.withTx(async (client) => {
      const res = await client.query(
        `UPDATE ${this.schema}.threads SET active_provider = $1, updated_at = $2 WHERE id = $3`,
        [provider, now, threadId],
      );
      if (res.rowCount === 0) throw new Error(`Thread not found: ${threadId}`);
      return this.loadWith(client, threadId);
    });
  }

  async setHcTerminal(
    threadId: string,
    provider: ProviderKind,
    hcTerminal: string,
  ): Promise<HandoffThread> {
    const now = new Date().toISOString();
    return this.withTx(async (client) => {
      await client.query(
        `INSERT INTO ${this.schema}.provider_sessions
           (thread_id, provider, hc_terminal, delivered_up_to_ordinal, last_completed_run_ordinal, updated_at)
         VALUES ($1, $2, $3, 0, 0, $4)
         ON CONFLICT (thread_id, provider) DO UPDATE SET
           hc_terminal = EXCLUDED.hc_terminal,
           updated_at = EXCLUDED.updated_at`,
        [threadId, provider, hcTerminal, now],
      );
      await client.query(
        `UPDATE ${this.schema}.threads SET updated_at = $1 WHERE id = $2`,
        [now, threadId],
      );
      return this.loadWith(client, threadId);
    });
  }

  async setParent(
    threadId: string,
    parentTerminal: string | null,
    parentProvider?: ProviderKind | null,
  ): Promise<HandoffThread> {
    const now = new Date().toISOString();
    return this.withTx(async (client) => {
      const res = await client.query(
        `UPDATE ${this.schema}.threads
         SET parent_terminal = $1,
             parent_provider = $2,
             updated_at = $3
         WHERE id = $4`,
        [parentTerminal, parentProvider ?? null, now, threadId],
      );
      if (res.rowCount === 0) throw new Error(`Thread not found: ${threadId}`);
      return this.loadWith(client, threadId);
    });
  }
}

export type { PoolClient };
