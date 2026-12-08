import assert from "node:assert/strict";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { describe, it } from "node:test";
import Database from "better-sqlite3";
import type { QueryResult, QueryResultRow } from "pg";
import {
  HandoffOrchestrator,
  PostgresThreadStore,
  type AdapterTurnRequest,
  type AdapterTurnResult,
  type DeliveryProbeResult,
  type PgClientLike,
  type PgPoolLike,
  type ProviderAdapter,
  type ProviderKind,
  type ThreadRun,
} from "../src/index.js";

/**
 * In-process PostgreSQL SQL translator backed by SQLite so we can exercise every
 * SQL statement, parameter binding, transaction (BEGIN/COMMIT/ROLLBACK), and
 * `SELECT ... FOR UPDATE` in `PostgresThreadStore` without requiring a live DB.
 */
class InMemoryPgPool implements PgPoolLike {
  private readonly db = new Database(":memory:");
  public readonly executedSql: string[] = [];

  private translate(
    sql: string,
    params: unknown[] = [],
  ): { sql: string; params: unknown[] } {
    let out = sql.trim();

    // Strip schema qualifier `herdr_handoff.` and `CREATE SCHEMA ...;`
    out = out.replace(/CREATE SCHEMA IF NOT EXISTS [a-zA-Z0-9_]+;/g, "");
    out = out.replace(/\b[a-zA-Z_][a-zA-Z0-9_]*\./g, (match) => {
      // Keep table aliases like t., r.
      return match.length > 3 ? "" : match;
    });
    // Strip PostgreSQL-only syntax for SQLite execution
    out = out.replace(/\bFOR UPDATE\b/gi, "");
    out = out.replace(/::(jsonb|int|text\[\])/gi, "");
    out = out.replace(/\bTIMESTAMPTZ\b/gi, "TEXT");
    out = out.replace(/\bJSONB\b/gi, "TEXT");
    out = out.replace(/\bBOOLEAN\b/gi, "INTEGER");
    out = out.replace(/\bDEFAULT FALSE\b/gi, "DEFAULT 0");
    out = out.replace(/\bGREATEST\(/gi, "MAX(");

    // Handle `= ANY($1)` for run_id array lookup
    const flatParams: unknown[] = [];
    let paramIdx = 0;

    if (/= ANY\(\$1\)/i.test(out) && Array.isArray(params[0])) {
      const arr = params[0] as unknown[];
      const placeholders = arr.map(() => "?").join(", ");
      out = out.replace(/= ANY\(\$1\)/i, `IN (${placeholders})`);
      for (const v of arr) flatParams.push(v);
      return { sql: out, params: flatParams };
    }

    // Replace $1, $2, ... with ?
    out = out.replace(/\$(\d+)/g, (_, numStr: string) => {
      const idx = Number(numStr) - 1;
      const val = params[idx];
      flatParams.push(typeof val === "boolean" ? (val ? 1 : 0) : (val ?? null));
      paramIdx++;
      return "?";
    });

    if (paramIdx === 0 && params.length > 0) {
      for (const v of params) {
        flatParams.push(typeof v === "boolean" ? (v ? 1 : 0) : (v ?? null));
      }
    }

    return { sql: out, params: flatParams };
  }

  async query<R extends QueryResultRow = QueryResultRow>(
    text: string,
    params?: unknown[],
  ): Promise<QueryResult<R>> {
    this.executedSql.push(text.trim());
    const trimmed = text.trim();

    if (/^(BEGIN|COMMIT|ROLLBACK)$/i.test(trimmed)) {
      this.db.exec(trimmed);
      return {
        command: trimmed.toUpperCase(),
        rowCount: 0,
        oid: 0,
        fields: [],
        rows: [],
      };
    }

    const translated = this.translate(text, params);

    // Multi-statement DDL (ensureSchema)
    if (translated.sql.includes("CREATE TABLE")) {
      this.db.exec(translated.sql);
      return { command: "DDL", rowCount: 0, oid: 0, fields: [], rows: [] };
    }

    const stmt = this.db.prepare(translated.sql);
    if (/^SELECT\b/i.test(translated.sql)) {
      const rows = stmt.all(...translated.params) as R[];
      return {
        command: "SELECT",
        rowCount: rows.length,
        oid: 0,
        fields: [],
        rows,
      };
    }

    const info = stmt.run(...translated.params);
    return {
      command: "EXEC",
      rowCount: info.changes,
      oid: 0,
      fields: [],
      rows: [],
    };
  }

  async connect(): Promise<PgClientLike> {
    return {
      query: this.query.bind(this),
      release: () => {},
    };
  }

  async end(): Promise<void> {
    this.db.close();
  }
}

class SimpleMockAdapter implements ProviderAdapter {
  public readonly requests: AdapterTurnRequest[] = [];

  constructor(
    public readonly provider: ProviderKind,
    private readonly sid: string,
  ) {}

  async executeTurn(req: AdapterTurnRequest): Promise<AdapterTurnResult> {
    this.requests.push(req);
    const reply = `[${this.provider}] ok: ${req.userPrompt}`;
    return {
      outcome: "accepted_completed",
      nativeSessionId: req.nativeSessionId ?? this.sid,
      nativeLogPath: null,
      assistantText: reply,
      items: [
        {
          id: `${this.provider}_${this.requests.length}`,
          runOrdinal: 0,
          provider: this.provider,
          kind: "assistant_message",
          role: "assistant",
          text: reply,
          timestamp: new Date().toISOString(),
        },
      ],
    };
  }

  async probeDelivery(): Promise<DeliveryProbeResult> {
    return "unknown";
  }

  async importNativeLog(): Promise<ThreadRun[]> {
    return [];
  }
}

describe("PostgresThreadStore", () => {
  it("runs schema init, FOR UPDATE transactions, and full Claude -> Codex -> Claude delta handoff", async () => {
    const workDir = mkdtempSync(join(tmpdir(), "herdr-pg-test-"));
    const pool = new InMemoryPgPool();
    const store = new PostgresThreadStore({
      pool,
      schema: "herdr_handoff",
    });

    try {
      const claude = new SimpleMockAdapter("claude", "claude-pg-1");
      const codex = new SimpleMockAdapter("codex", "codex-pg-2");
      const orch = new HandoffOrchestrator(store, [claude, codex]);

      const thread = await store.create({
        cwd: workDir,
        initialProvider: "claude",
      });

      // Turn 1 (Claude on main-host)
      const r1 = await orch.sendTurn({
        threadId: thread.id,
        provider: "claude",
        prompt: "Initial architecture task",
      });
      assert.equal(r1.run.ordinal, 1);
      assert.equal(r1.thread.sessions.claude.deliveredUpToOrdinal, 1);

      // Turn 2 (Codex on laptop -> full handoff of run 1)
      const r2 = await orch.sendTurn({
        threadId: thread.id,
        provider: "codex",
        prompt: "Implement feature from laptop",
      });
      assert.equal(r2.handoff?.strategy, "full_thread_summary");
      assert.deepEqual(r2.handoff?.coveredRunOrdinals, { from: 1, to: 1 });
      assert.equal(r2.handoff?.delivery.status, "delivered");
      assert.equal(r2.thread.sessions.codex.deliveredUpToOrdinal, 2);

      // Turn 3 (Claude back on main-host -> delta ONLY of run 2)
      const r3 = await orch.sendTurn({
        threadId: thread.id,
        provider: "claude",
        prompt: "Review laptop work",
      });
      assert.equal(r3.handoff?.strategy, "delta_since_target_last_seen");
      assert.deepEqual(r3.handoff?.coveredRunOrdinals, { from: 2, to: 2 });
      assert.equal(r3.thread.sessions.claude.deliveredUpToOrdinal, 3);

      const lastClaudePrompt = claude.requests.at(-1)!.effectivePrompt;
      assert.match(lastClaudePrompt, /Implement feature from laptop/);
      assert.doesNotMatch(lastClaudePrompt, /Run #1 \|/);

      // Verify PostgreSQL-specific schema + row-level locking were used
      assert.ok(
        pool.executedSql.some((s) =>
          s.includes("CREATE SCHEMA IF NOT EXISTS herdr_handoff"),
        ),
      );
      assert.ok(
        pool.executedSql.some((s) => s.includes("FOR UPDATE")),
      );
      assert.ok(
        pool.executedSql.some((s) => s.includes("GREATEST(")),
      );

      const summaries = await store.list();
      assert.equal(summaries.length, 1);
      assert.equal(summaries[0]!.runCount, 3);
    } finally {
      await pool.end();
      rmSync(workDir, { recursive: true, force: true });
    }
  });

  it("rejects invalid PostgreSQL schema identifiers to prevent SQL injection", () => {
    assert.throws(
      () =>
        new PostgresThreadStore({
          connectionString: "postgres://localhost/test",
          schema: "public; DROP TABLE threads;--",
        }),
      /Invalid PostgreSQL schema/,
    );
  });
});
