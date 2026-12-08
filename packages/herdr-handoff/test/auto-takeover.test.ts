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
});
