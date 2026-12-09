import assert from "node:assert/strict";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { describe, it } from "node:test";
import {
  ContextHandoffDeliveryUncertainError,
  HandoffOrchestrator,
  HttpStoreServer,
  HttpThreadStore,
  parseClaudeNativeLog,
  parseCodexNativeLog,
  selectHistory,
  SqliteThreadStore,
  type AdapterTurnRequest,
  type AdapterTurnResult,
  type DeliveryProbeResult,
  type ProviderAdapter,
  type ProviderKind,
  type ThreadRun,
} from "../src/index.js";

class MockAdapter implements ProviderAdapter {
  public readonly receivedRequests: AdapterTurnRequest[] = [];
  public nextBehavior:
    | ((req: AdapterTurnRequest, callNum: number) => AdapterTurnResult)
    | null = null;
  public probeResult: DeliveryProbeResult = "unknown";
  private callCount = 0;

  constructor(
    public readonly provider: ProviderKind,
    private readonly defaultSessionId: string,
  ) {}

  async executeTurn(req: AdapterTurnRequest): Promise<AdapterTurnResult> {
    this.callCount++;
    this.receivedRequests.push(req);
    if (this.nextBehavior) {
      const fn = this.nextBehavior;
      this.nextBehavior = null;
      return fn(req, this.callCount);
    }
    const sid = req.nativeSessionId ?? this.defaultSessionId;
    const reply = `[${this.provider}#${this.callCount}] handled: ${req.userPrompt}`;
    return {
      outcome: "accepted_completed",
      nativeSessionId: sid,
      nativeLogPath: null,
      assistantText: reply,
      items: [
        {
          id: `${this.provider}_asst_${this.callCount}`,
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
    return this.probeResult;
  }

  async importNativeLog(): Promise<ThreadRun[]> {
    return [];
  }
}

function makeTempDir(prefix: string): string {
  return mkdtempSync(join(tmpdir(), prefix));
}

describe("herdr-handoff MVP (SQLite WAL + Remote HTTP)", () => {
  it("Claude -> Codex -> Claude: single thread ID, full handoff on first switch, strictly delta on return, cwd preserved", async () => {
    const dir = makeTempDir("herdr-handoff-roundtrip-");
    const workDir = makeTempDir("herdr-handoff-worktree-");
    const store = new SqliteThreadStore(dir);
    try {
      const claude = new MockAdapter("claude", "claude-sess-111");
      const codex = new MockAdapter("codex", "codex-sess-222");
      const orch = new HandoffOrchestrator(store, [claude, codex]);

      const thread = await store.create({
        cwd: workDir,
        initialProvider: "claude",
      });
      const threadId = thread.id;

      // Turn 1 (Claude)
      const r1 = await orch.sendTurn({
        threadId,
        provider: "claude",
        prompt: "Initial goal: build a tiny CSV parser",
      });
      assert.equal(r1.run.ordinal, 1);
      assert.equal(r1.handoff, null);
      assert.equal(r1.thread.sessions.claude.nativeSessionId, "claude-sess-111");
      assert.equal(r1.thread.sessions.claude.deliveredUpToOrdinal, 1);

      // Turn 2 (Claude) with tool result
      claude.nextBehavior = (req) => ({
        outcome: "accepted_completed",
        nativeSessionId: req.nativeSessionId ?? "claude-sess-111",
        nativeLogPath: null,
        assistantText: "Tests pass for basic CSV.",
        items: [
          {
            id: "tool_cmd_2",
            runOrdinal: 0,
            provider: "claude",
            kind: "command_result",
            role: "tool",
            command: "npm test",
            exitCode: 0,
            text: "3 passing",
            timestamp: new Date().toISOString(),
          },
          {
            id: "asst_2",
            runOrdinal: 0,
            provider: "claude",
            kind: "assistant_message",
            role: "assistant",
            text: "Tests pass for basic CSV.",
            timestamp: new Date().toISOString(),
          },
        ],
      });
      const r2 = await orch.sendTurn({
        threadId,
        provider: "claude",
        prompt: "Run tests and report",
      });
      assert.equal(r2.run.ordinal, 2);
      assert.equal(r2.handoff, null);

      // Turn 3 (Switch Claude -> Codex): first switch => full_thread_summary covering runs 1..2
      const r3 = await orch.sendTurn({
        threadId,
        provider: "codex",
        prompt: "Add quoted-field support",
      });
      assert.equal(r3.thread.id, threadId);
      assert.equal(r3.thread.cwd, workDir);
      assert.equal(r3.run.ordinal, 3);
      assert.ok(r3.handoff);
      assert.equal(r3.handoff.strategy, "full_thread_summary");
      assert.deepEqual(r3.handoff.coveredRunOrdinals, { from: 1, to: 2 });
      assert.equal(r3.handoff.delivery.status, "delivered");
      assert.equal(r3.thread.sessions.codex.deliveredUpToOrdinal, 3);

      const codexReq1 = codex.receivedRequests[0]!;
      assert.equal(codexReq1.cwd, workDir);
      assert.match(codexReq1.effectivePrompt, /<herdr_handoff_context /);
      assert.match(
        codexReq1.effectivePrompt,
        /Initial goal: build a tiny CSV parser/,
      );
      assert.match(codexReq1.effectivePrompt, /3 passing/);
      assert.match(
        codexReq1.effectivePrompt,
        /<current_user_request>\nAdd quoted-field support\n<\/current_user_request>/,
      );

      // Turn 4 (Codex continues): no handoff needed
      const r4 = await orch.sendTurn({
        threadId,
        provider: "codex",
        prompt: "Also handle escaped quotes",
      });
      assert.equal(r4.run.ordinal, 4);
      assert.equal(r4.handoff, null);
      assert.equal(codex.receivedRequests[1]!.nativeSessionId, "codex-sess-222");

      // Turn 5 (Switch Codex -> Claude): resume => strictly delta covering ONLY runs 3..4
      const r5 = await orch.sendTurn({
        threadId,
        provider: "claude",
        prompt: "Review Codex's changes and summarize",
      });
      assert.equal(r5.thread.id, threadId);
      assert.equal(r5.run.ordinal, 5);
      assert.ok(r5.handoff);
      assert.equal(r5.handoff.strategy, "delta_since_target_last_seen");
      assert.deepEqual(r5.handoff.coveredRunOrdinals, { from: 3, to: 4 });
      assert.equal(r5.handoff.delivery.status, "delivered");
      assert.equal(r5.thread.sessions.claude.deliveredUpToOrdinal, 5);

      const claudeReq3 = claude.receivedRequests[2]!;
      assert.equal(claudeReq3.nativeSessionId, "claude-sess-111");
      assert.match(
        claudeReq3.effectivePrompt,
        /strategy="delta_since_target_last_seen"/,
      );
      assert.match(claudeReq3.effectivePrompt, /covered_runs="3\.\.4"/);
      assert.match(claudeReq3.effectivePrompt, /Add quoted-field support/);
      assert.match(claudeReq3.effectivePrompt, /Also handle escaped quotes/);
      assert.doesNotMatch(claudeReq3.effectivePrompt, /Run #1 \|/);
      assert.doesNotMatch(claudeReq3.effectivePrompt, /Run #2 \|/);
      assert.match(
        claudeReq3.effectivePrompt,
        /<current_user_request>\nReview Codex's changes and summarize\n<\/current_user_request>/,
      );

      // Lightweight list() returns summary with runCount without loading items
      const list = await store.list();
      assert.equal(list.length, 1);
      assert.equal(list[0]!.runCount, 5);
    } finally {
      store.close();
      rmSync(dir, { recursive: true, force: true });
      rmSync(workDir, { recursive: true, force: true });
    }
  });

  it("commits delivery cursor ONLY after confirmed acceptance and handles retry without double injection", async () => {
    const dir = makeTempDir("herdr-handoff-retry-");
    const store = new SqliteThreadStore(dir);
    try {
      const claude = new MockAdapter("claude", "claude-s1");
      const codex = new MockAdapter("codex", "codex-s2");
      const orch = new HandoffOrchestrator(store, [claude, codex]);

      const thread = await store.create({
        cwd: dir,
        initialProvider: "claude",
      });
      await orch.sendTurn({
        threadId: thread.id,
        provider: "claude",
        prompt: "Step 1",
      });

      // Case A: Rejected before acceptance -> status=unsent, cursor stays 0, clean retry delivers once
      codex.nextBehavior = () => ({
        outcome: "rejected_before_acceptance",
        nativeSessionId: null,
        nativeLogPath: null,
        items: [],
        assistantText: "",
        error: "spawn ENOENT",
      });
      const failed = await orch.sendTurn({
        threadId: thread.id,
        provider: "codex",
        prompt: "Step 2 on codex",
      });
      assert.equal(failed.run.status, "failed");
      assert.equal(failed.handoff?.delivery.status, "unsent");
      assert.equal(failed.thread.sessions.codex.deliveredUpToOrdinal, 0);

      // Retry succeeds cleanly
      const retried = await orch.sendTurn({
        threadId: thread.id,
        provider: "codex",
        prompt: "Step 2 on codex",
      });
      assert.equal(retried.run.status, "completed");
      assert.equal(retried.handoff?.delivery.status, "delivered");
      assert.equal(retried.thread.sessions.codex.deliveredUpToOrdinal, 3);

      // Case B: Ambiguous interruption where probe confirms handoff WAS delivered -> NO double injection!
      await orch.sendTurn({
        threadId: thread.id,
        provider: "codex",
        prompt: "Step 3 on codex",
      });

      claude.probeResult = "unknown";
      claude.nextBehavior = () => ({
        outcome: "ambiguous_interrupted",
        nativeSessionId: "claude-s1",
        nativeLogPath: null,
        items: [],
        assistantText: "",
        error: "SIGTERM mid-turn",
      });
      const interrupted = await orch.sendTurn({
        threadId: thread.id,
        provider: "claude",
        prompt: "Return to claude",
      });
      assert.equal(interrupted.run.status, "interrupted");
      assert.equal(interrupted.handoff?.delivery.status, "uncertain");
      assert.equal(interrupted.thread.sessions.claude.deliveredUpToOrdinal, 1);

      // Attempting another send while probe still says "unknown" MUST refuse blind re-injection
      await assert.rejects(
        () =>
          orch.sendTurn({
            threadId: thread.id,
            provider: "claude",
            prompt: "Retry return to claude",
          }),
        ContextHandoffDeliveryUncertainError,
      );

      // Now simulate native log probe finding the handoff_id actually landed in Claude's session
      claude.probeResult = "delivered";
      const afterReconcile = await orch.sendTurn({
        threadId: thread.id,
        provider: "claude",
        prompt: "Continue after reconcile",
      });
      assert.ok(afterReconcile.reconciledPreviousHandoff);
      assert.equal(
        afterReconcile.reconciledPreviousHandoff.delivery.status,
        "delivered",
      );
      const lastClaudeReq = claude.receivedRequests.at(-1)!;
      assert.doesNotMatch(lastClaudeReq.effectivePrompt, /Step 2 on codex/);
      assert.doesNotMatch(lastClaudeReq.effectivePrompt, /Step 3 on codex/);
    } finally {
      store.close();
      rmSync(dir, { recursive: true, force: true });
    }
  });

  it("supports remote laptop agents via HttpStoreServer + HttpThreadStore with Bearer auth", async () => {
    const dir = makeTempDir("herdr-handoff-http-");
    const sqlite = new SqliteThreadStore(dir);
    const server = new HttpStoreServer(sqlite, {
      host: "127.0.0.1",
      port: 0,
      token: "test-secret-token",
    });

    try {
      const { url } = await server.start();

      // Unauthorized client must be rejected with 401
      const unauthStore = new HttpThreadStore({ baseUrl: url });
      await assert.rejects(() => unauthStore.list(), /Unauthorized/);

      // Authorized remote client (simulating laptop agent connecting to homelab host)
      const remoteStore = new HttpThreadStore({
        baseUrl: url,
        token: "test-secret-token",
      });

      const localClaude = new MockAdapter("claude", "claude-main-host");
      const laptopCodex = new MockAdapter("codex", "codex-laptop");
      const localOrch = new HandoffOrchestrator(sqlite, [
        localClaude,
        laptopCodex,
      ]);
      const laptopOrch = new HandoffOrchestrator(remoteStore, [
        localClaude,
        laptopCodex,
      ]);

      // Turn 1 on homelab host (local SQLite)
      const thread = await sqlite.create({
        cwd: dir,
        initialProvider: "claude",
      });
      await localOrch.sendTurn({
        threadId: thread.id,
        provider: "claude",
        prompt: "Work started on homelab host",
      });

      // Turn 2 on laptop (remote HTTP client -> homelab host SQLite)
      const laptopTurn = await laptopOrch.sendTurn({
        threadId: thread.id,
        provider: "codex",
        prompt: "Continue on laptop with Codex",
      });
      assert.equal(laptopTurn.handoff?.strategy, "full_thread_summary");
      assert.deepEqual(laptopTurn.handoff?.coveredRunOrdinals, {
        from: 1,
        to: 1,
      });
      assert.equal(laptopTurn.handoff?.delivery.status, "delivered");

      // Turn 3 back on homelab host -> receives ONLY delta (run 2 from laptop)
      const backLocal = await localOrch.sendTurn({
        threadId: thread.id,
        provider: "claude",
        prompt: "Finish on homelab host",
      });
      assert.equal(backLocal.handoff?.strategy, "delta_since_target_last_seen");
      assert.deepEqual(backLocal.handoff?.coveredRunOrdinals, {
        from: 2,
        to: 2,
      });
      const lastClaudeReq = localClaude.receivedRequests.at(-1)!;
      assert.match(lastClaudeReq.effectivePrompt, /Continue on laptop with Codex/);
      assert.doesNotMatch(lastClaudeReq.effectivePrompt, /Run #1 \|/);
    } finally {
      await server.stop();
      sqlite.close();
      rmSync(dir, { recursive: true, force: true });
    }
  });

  it("enforces history budget: keeps first request + recent messages/results in chronological order", () => {
    const runs: ThreadRun[] = [
      {
        id: "r1",
        ordinal: 1,
        provider: "claude",
        nativeSessionId: "s1",
        status: "completed",
        prompt: "FIRST_REQUEST_GOAL: migrate auth to JWT",
        startedAt: "2026-12-08T10:00:00Z",
        completedAt: "2026-12-08T10:01:00Z",
        items: [
          {
            id: "i1_u",
            runOrdinal: 1,
            provider: "claude",
            kind: "user_message",
            role: "user",
            text: "FIRST_REQUEST_GOAL: migrate auth to JWT",
            timestamp: "2026-12-08T10:00:00Z",
          },
          {
            id: "i1_a",
            runOrdinal: 1,
            provider: "claude",
            kind: "assistant_message",
            role: "assistant",
            text: "MIDDLE_NOISE_1 " + "x".repeat(400),
            timestamp: "2026-12-08T10:01:00Z",
          },
        ],
      },
      {
        id: "r2",
        ordinal: 2,
        provider: "claude",
        nativeSessionId: "s1",
        status: "completed",
        prompt: "MIDDLE_TURN_2 " + "y".repeat(400),
        startedAt: "2026-12-08T10:02:00Z",
        completedAt: "2026-12-08T10:03:00Z",
        items: [
          {
            id: "i2_u",
            runOrdinal: 2,
            provider: "claude",
            kind: "user_message",
            role: "user",
            text: "MIDDLE_TURN_2 " + "y".repeat(400),
            timestamp: "2026-12-08T10:02:00Z",
          },
          {
            id: "i2_a",
            runOrdinal: 2,
            provider: "claude",
            kind: "assistant_message",
            role: "assistant",
            text: "MIDDLE_RESP_2 " + "z".repeat(400),
            timestamp: "2026-12-08T10:03:00Z",
          },
        ],
      },
      {
        id: "r3",
        ordinal: 3,
        provider: "claude",
        nativeSessionId: "s1",
        status: "completed",
        prompt: "LATEST_PROMPT: verify token refresh",
        startedAt: "2026-12-08T10:04:00Z",
        completedAt: "2026-12-08T10:05:00Z",
        items: [
          {
            id: "i3_u",
            runOrdinal: 3,
            provider: "claude",
            kind: "user_message",
            role: "user",
            text: "LATEST_PROMPT: verify token refresh",
            timestamp: "2026-12-08T10:04:00Z",
          },
          {
            id: "i3_cmd",
            runOrdinal: 3,
            provider: "claude",
            kind: "command_result",
            role: "tool",
            command: "pytest",
            exitCode: 0,
            text: "LATEST_RESULT: 12 passed",
            timestamp: "2026-12-08T10:05:00Z",
          },
        ],
      },
    ];

    const selected = selectHistory(runs, {
      maxChars: 420,
      maxToolOutputChars: 150,
      maxFirstRequestChars: 150,
    });

    assert.ok(selected.omittedItems > 0);
    assert.equal(selected.selectedItems[0]!.id, "i1_u");
    assert.equal(selected.selectedItems.at(-1)!.id, "i3_cmd");
    for (let i = 1; i < selected.selectedItems.length; i++) {
      assert.ok(
        selected.selectedItems[i]!.runOrdinal >=
          selected.selectedItems[i - 1]!.runOrdinal,
      );
    }
  });

  it("parses native Claude Code and Codex JSONL session logs (without PTY scrollback)", () => {
    const dir = makeTempDir("herdr-handoff-logs-");
    try {
      const claudeLog = join(dir, "claude-session.jsonl");
      writeFileSync(
        claudeLog,
        [
          JSON.stringify({
            type: "user",
            uuid: "u1",
            sessionId: "claude-uuid-1",
            timestamp: "2026-12-08T12:00:00Z",
            message: { role: "user", content: "Check package.json" },
          }),
          JSON.stringify({
            type: "assistant",
            uuid: "a1",
            sessionId: "claude-uuid-1",
            timestamp: "2026-12-08T12:00:02Z",
            message: {
              role: "assistant",
              content: [
                {
                  type: "tool_use",
                  id: "tu_1",
                  name: "Read",
                  input: { file_path: "package.json" },
                },
              ],
            },
          }),
          JSON.stringify({
            type: "user",
            uuid: "u1_res",
            sessionId: "claude-uuid-1",
            timestamp: "2026-12-08T12:00:03Z",
            message: {
              role: "user",
              content: [
                {
                  type: "tool_result",
                  tool_use_id: "tu_1",
                  content: '{"name":"demo"}',
                },
              ],
            },
          }),
          JSON.stringify({
            type: "assistant",
            uuid: "a2",
            sessionId: "claude-uuid-1",
            timestamp: "2026-12-08T12:00:05Z",
            message: {
              role: "assistant",
              content: [{ type: "text", text: "The package name is demo." }],
            },
          }),
        ].join("\n"),
        "utf8",
      );

      const claudeRuns = parseClaudeNativeLog(claudeLog, 1);
      assert.equal(claudeRuns.length, 1);
      assert.equal(claudeRuns[0]!.nativeSessionId, "claude-uuid-1");
      assert.equal(claudeRuns[0]!.prompt, "Check package.json");
      assert.equal(claudeRuns[0]!.items.length, 4);
      assert.equal(claudeRuns[0]!.items[2]!.kind, "tool_result");
      assert.equal(claudeRuns[0]!.items[3]!.text, "The package name is demo.");

      const codexLog = join(dir, "rollout-2026-12-08-codex-uuid-2.jsonl");
      writeFileSync(
        codexLog,
        [
          JSON.stringify({
            type: "session_meta",
            timestamp: "2026-12-08T12:10:00Z",
            payload: { id: "codex-uuid-2", cwd: "/tmp/demo" },
          }),
          JSON.stringify({
            type: "response_item",
            timestamp: "2026-12-08T12:10:01Z",
            payload: {
              type: "message",
              role: "user",
              id: "msg_1",
              content: [
                { type: "input_text", text: "Fix the failing lint rule" },
              ],
            },
          }),
          JSON.stringify({
            type: "response_item",
            timestamp: "2026-12-08T12:10:03Z",
            payload: {
              type: "custom_tool_call",
              call_id: "c1",
              name: "shell",
              input: "npm run lint",
            },
          }),
          JSON.stringify({
            type: "response_item",
            timestamp: "2026-12-08T12:10:04Z",
            payload: {
              type: "custom_tool_call_output",
              call_id: "c1",
              output: "0 errors",
            },
          }),
          JSON.stringify({
            type: "response_item",
            timestamp: "2026-12-08T12:10:05Z",
            payload: {
              type: "message",
              role: "assistant",
              content: [
                { type: "output_text", text: "Lint passes with 0 errors." },
              ],
            },
          }),
        ].join("\n"),
        "utf8",
      );

      const codexRuns = parseCodexNativeLog(codexLog, 2);
      assert.equal(codexRuns.length, 1);
      assert.equal(codexRuns[0]!.ordinal, 2);
      assert.equal(codexRuns[0]!.nativeSessionId, "codex-uuid-2");
      assert.equal(codexRuns[0]!.prompt, "Fix the failing lint rule");
      assert.equal(codexRuns[0]!.items.length, 4);
      assert.equal(codexRuns[0]!.items[2]!.kind, "tool_result");
      assert.equal(codexRuns[0]!.items[3]!.text, "Lint passes with 0 errors.");
    } finally {
      rmSync(dir, { recursive: true, force: true });
    }
  });
});
