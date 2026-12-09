import assert from "node:assert/strict";
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { describe, it } from "node:test";
import {
  AutoTakeoverEngine,
  encodeClaudeProjectDir,
  SqliteThreadStore,
} from "../src/index.js";

describe("Automatic takeover via UserPromptSubmit + Stop hooks", () => {
  it("automatically hands off Claude -> Codex -> Claude by cwd with zero manual init/sync and delta-only return", async () => {
    const root = mkdtempSync(join(tmpdir(), "herdr-auto-takeover-"));
    const workDir = join(root, "repo");
    const claudeHome = join(root, "claude-home");
    const codexHome = join(root, "codex-home");
    const stateDir = join(root, "state");

    mkdirSync(workDir, { recursive: true });
    const claudeProjDir = join(
      claudeHome,
      "projects",
      encodeClaudeProjectDir(workDir),
    );
    mkdirSync(claudeProjDir, { recursive: true });
    const codexDayDir = join(codexHome, "sessions", "2026", "12", "08");
    mkdirSync(codexDayDir, { recursive: true });

    const store = new SqliteThreadStore(stateDir);
    const engine = new AutoTakeoverEngine(store, {
      discovery: { claudeHome, codexHome },
    });

    try {
      const claudeSessionId = "claude-auto-111";
      const claudeLog = join(claudeProjDir, `${claudeSessionId}.jsonl`);
      const codexSessionId = "codex-auto-222";
      const codexLog = join(
        codexDayDir,
        `rollout-2026-12-08T22-00-00-${codexSessionId}.jsonl`,
      );

      // 1. User runs Turn 1 in Claude Code interactively
      const claudePrompt1 = await engine.handlePromptSubmit("claude", {
        cwd: workDir,
        session_id: claudeSessionId,
        prompt: "Audit database migrations",
      });
      assert.equal(claudePrompt1.injected, false);

      writeFileSync(
        claudeLog,
        [
          JSON.stringify({
            type: "user",
            uuid: "c_u1",
            sessionId: claudeSessionId,
            timestamp: "2026-12-08T22:00:01Z",
            message: { role: "user", content: "Audit database migrations" },
          }),
          JSON.stringify({
            type: "assistant",
            uuid: "c_a1",
            sessionId: claudeSessionId,
            timestamp: "2026-12-08T22:00:05Z",
            message: {
              role: "assistant",
              content: [
                { type: "text", text: "Found missing index on users.email." },
              ],
            },
          }),
        ].join("\n") + "\n",
        "utf8",
      );

      const claudeStop1 = await engine.handleStop("claude", {
        cwd: workDir,
        session_id: claudeSessionId,
        transcript_path: claudeLog,
      });
      assert.equal(claudeStop1.syncedRuns, 1);

      // 2. Staying in Claude Code for another turn -> NO handoff injected
      const claudePrompt2 = await engine.handlePromptSubmit("claude", {
        cwd: workDir,
        session_id: claudeSessionId,
        prompt: "Also check orders table",
      });
      assert.equal(claudePrompt2.injected, false);

      // 3. User opens Codex in the SAME repo and types a prompt -> AUTOMATIC full handoff!
      const codexPrompt1 = await engine.handlePromptSubmit("codex", {
        cwd: workDir,
        session_id: codexSessionId,
        prompt: "Add the missing migration",
      });
      assert.equal(codexPrompt1.injected, true);
      assert.ok(codexPrompt1.handoff);
      assert.equal(codexPrompt1.handoff.strategy, "full_thread_summary");
      assert.deepEqual(codexPrompt1.handoff.coveredRunOrdinals, {
        from: 1,
        to: 1,
      });
      assert.match(
        codexPrompt1.additionalContext!,
        /Found missing index on users\.email/,
      );

      // Codex finishes its turn and writes its rollout log
      writeFileSync(
        codexLog,
        [
          JSON.stringify({
            type: "session_meta",
            timestamp: "2026-12-08T22:05:00Z",
            payload: { id: codexSessionId, cwd: workDir },
          }),
          JSON.stringify({
            type: "response_item",
            timestamp: "2026-12-08T22:05:01Z",
            payload: {
              type: "message",
              role: "user",
              id: "cx_u1",
              content: [{ type: "input_text", text: "Add the missing migration" }],
            },
          }),
          JSON.stringify({
            type: "response_item",
            timestamp: "2026-12-08T22:05:10Z",
            payload: {
              type: "message",
              role: "assistant",
              content: [
                {
                  type: "output_text",
                  text: "Created 004_users_email_idx.sql and verified.",
                },
              ],
            },
          }),
        ].join("\n") + "\n",
        "utf8",
      );

      const codexStop1 = await engine.handleStop("codex", {
        cwd: workDir,
        session_id: codexSessionId,
        transcript_path: codexLog,
      });
      assert.equal(codexStop1.syncedRuns, 1);
      assert.equal(codexStop1.confirmedHandoffs, 1);

      // 4. User switches BACK to Claude Code -> AUTOMATIC delta-only handoff (ONLY Codex's run #2!)
      const claudeReturn = await engine.handlePromptSubmit("claude", {
        cwd: workDir,
        session_id: claudeSessionId,
        prompt: "Review the migration SQL",
      });
      assert.equal(claudeReturn.injected, true);
      assert.ok(claudeReturn.handoff);
      assert.equal(
        claudeReturn.handoff.strategy,
        "delta_since_target_last_seen",
      );
      assert.deepEqual(claudeReturn.handoff.coveredRunOrdinals, {
        from: 2,
        to: 2,
      });
      assert.match(
        claudeReturn.additionalContext!,
        /004_users_email_idx\.sql/,
      );
      // Must NOT repeat Claude's own Run #1!
      assert.doesNotMatch(claudeReturn.additionalContext!, /Run #1 \|/);

      // 5. Simulate crash before Stop where handoff_id actually landed in Claude's log -> NO double injection!
      writeFileSync(
        claudeLog,
        `${JSON.stringify({
          type: "user",
          uuid: "c_u2",
          sessionId: claudeSessionId,
          timestamp: "2026-12-08T22:06:00Z",
          message: {
            role: "user",
            content: `${claudeReturn.additionalContext}\nReview the migration SQL`,
          },
        })}\n`,
        { flag: "a" },
      );

      const claudeRetry = await engine.handlePromptSubmit("claude", {
        cwd: workDir,
        session_id: claudeSessionId,
        transcript_path: claudeLog,
        prompt: "Next question",
      });
      assert.equal(claudeRetry.reconciledCount, 1);
      assert.equal(claudeRetry.injected, false);
    } finally {
      store.close();
      rmSync(root, { recursive: true, force: true });
    }
  });

  it("supports arbitrary N-agent takeover chains: claude -> agy -> pi -> opencode -> claude (delta only on return)", async () => {
    const root = mkdtempSync(join(tmpdir(), "herdr-multi-agent-"));
    const workDir = join(root, "repo");
    mkdirSync(workDir, { recursive: true });
    const store = new SqliteThreadStore(join(root, "state"));
    const engine = new AutoTakeoverEngine(store);

    try {
      // Turn 1: claude starts the thread
      const t1 = await engine.recordCompletedTurn({
        provider: "claude",
        cwd: workDir,
        nativeSessionId: "claude-s1",
        prompt: "Design caching layer",
        response: "Proposed Redis + local LRU.",
      });
      assert.equal(t1.runOrdinal, 1);

      // Turn 2: agy takes over -> gets full history (run 1 from claude)
      const agyCtx = await engine.handlePromptSubmit("agy", {
        cwd: workDir,
        session_id: "agy-conv-1",
      });
      assert.equal(agyCtx.injected, true);
      assert.equal(agyCtx.handoff?.strategy, "full_thread_summary");
      assert.deepEqual(agyCtx.handoff?.coveredRunOrdinals, { from: 1, to: 1 });
      assert.match(agyCtx.additionalContext!, /Proposed Redis \+ local LRU/);

      const t2 = await engine.recordCompletedTurn({
        provider: "agy",
        cwd: workDir,
        nativeSessionId: "agy-conv-1",
        prompt: "Implement LRU module",
        response: "Created src/lru.ts.",
      });
      assert.equal(t2.runOrdinal, 2);
      assert.equal(t2.confirmedHandoffs, 1);

      // Turn 3: pi takes over -> gets full history (runs 1..2 from claude + agy)
      const piCtx = await engine.handlePromptSubmit("pi", {
        cwd: workDir,
        session_id: "pi-sess-1",
      });
      assert.equal(piCtx.injected, true);
      assert.deepEqual(piCtx.handoff?.coveredRunOrdinals, { from: 1, to: 2 });
      assert.match(piCtx.additionalContext!, /Design caching layer/);
      assert.match(piCtx.additionalContext!, /Created src\/lru\.ts/);

      const t3 = await engine.recordCompletedTurn({
        provider: "pi",
        cwd: workDir,
        nativeSessionId: "pi-sess-1",
        prompt: "Write unit tests for LRU",
        response: "Added 6 passing LRU tests.",
      });
      assert.equal(t3.runOrdinal, 3);
      assert.equal(t3.confirmedHandoffs, 1);

      // Turn 4: opencode takes over -> gets runs 1..3
      const ocCtx = await engine.handlePromptSubmit("opencode", {
        cwd: workDir,
        session_id: "oc-sess-1",
      });
      assert.equal(ocCtx.injected, true);
      assert.deepEqual(ocCtx.handoff?.coveredRunOrdinals, { from: 1, to: 3 });

      const t4 = await engine.recordCompletedTurn({
        provider: "opencode",
        cwd: workDir,
        nativeSessionId: "oc-sess-1",
        prompt: "Wire LRU into API handler",
        response: "Integrated LRU in src/api.ts.",
      });
      assert.equal(t4.runOrdinal, 4);
      assert.equal(t4.confirmedHandoffs, 1);

      // Turn 5: claude returns -> gets STRICTLY delta runs 2..4 (agy + pi + opencode), NOT run 1!
      const claudeReturn = await engine.handlePromptSubmit("claude", {
        cwd: workDir,
        session_id: "claude-s1",
      });
      assert.equal(claudeReturn.injected, true);
      assert.equal(
        claudeReturn.handoff?.strategy,
        "delta_since_target_last_seen",
      );
      assert.deepEqual(claudeReturn.handoff?.coveredRunOrdinals, {
        from: 2,
        to: 4,
      });
      assert.match(claudeReturn.additionalContext!, /Created src\/lru\.ts/);
      assert.match(
        claudeReturn.additionalContext!,
        /Added 6 passing LRU tests/,
      );
      assert.match(
        claudeReturn.additionalContext!,
        /Integrated LRU in src\/api\.ts/,
      );
      assert.doesNotMatch(claudeReturn.additionalContext!, /Run #1 \|/);
    } finally {
      store.close();
      rmSync(root, { recursive: true, force: true });
    }
  });
});
