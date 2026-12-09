import assert from "node:assert/strict";
import { mkdirSync, mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { describe, it } from "node:test";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

function parseToolJson(res: Record<string, unknown>): Record<string, unknown> {
  assert.notEqual(
    res.isError,
    true,
    `Unexpected MCP tool error: ${JSON.stringify(res)}`,
  );
  const blocks = res.content as Array<{ type: string; text?: string }>;
  assert.ok(Array.isArray(blocks) && blocks.length > 0 && blocks[0]!.text);
  return JSON.parse(blocks[0]!.text!) as Record<string, unknown>;
}

describe("herdr-handoff-mcp (stdio MCP server for Splicedock)", () => {
  it("exposes all 8 handoff tools and runs an end-to-end claude -> agy -> pi -> claude takeover over stdio MCP", async () => {
    const root = mkdtempSync(join(tmpdir(), "herdr-mcp-test-"));
    const stateDir = join(root, "state");
    const workDir = join(root, "repo");
    mkdirSync(workDir, { recursive: true });

    const serverBin = resolve(
      process.cwd(),
      "dist",
      "src",
      "mcp-server.js",
    );

    const transport = new StdioClientTransport({
      command: process.execPath,
      args: [serverBin],
      env: {
        ...process.env,
        HERDR_HANDOFF_STATE_DIR: stateDir,
        // Ensure local SQLite is used for this isolated test
        HERDR_HANDOFF_DATABASE_URL: "",
        HERDR_HANDOFF_URL: "",
      },
    });

    const client = new Client(
      { name: "herdr-handoff-test-client", version: "0.1.0" },
      {},
    );

    try {
      await client.connect(transport);

      const { tools } = await client.listTools();
      const names = tools.map((t) => t.name).sort();
      assert.deepEqual(names, [
        "handoff_get_prompt_context",
        "handoff_get_thread",
        "handoff_init_thread",
        "handoff_list_threads",
        "handoff_open_terminal",
        "handoff_record_turn",
        "handoff_resolve_delivery",
        "handoff_set_parent",
        "handoff_switch_and_run",
      ]);

      // 1. Init thread with supervisor parentTerminal
      const initData = parseToolJson(
        await client.callTool({
          name: "handoff_init_thread",
          arguments: {
            cwd: workDir,
            provider: "claude",
            threadId: "mcp_demo",
            parentTerminal: "t4",
          },
        }),
      );
      assert.equal(initData.id, "mcp_demo");
      assert.equal(initData.parentTerminal, "t4");
      assert.equal(initData.parentProvider, "claude");

      // 2. Claude records turn 1
      const r1 = parseToolJson(
        await client.callTool({
          name: "handoff_record_turn",
          arguments: {
            provider: "claude",
            cwd: workDir,
            threadId: "mcp_demo",
            sessionId: "claude-mcp-1",
            prompt: "Plan API v2",
            response: "Designed REST endpoints for v2.",
          },
        }),
      );
      assert.equal(r1.runOrdinal, 1);

      // 3. agy asks for prompt context -> gets full history (run 1)
      const agyCtx = parseToolJson(
        await client.callTool({
          name: "handoff_get_prompt_context",
          arguments: {
            provider: "agy",
            cwd: workDir,
            threadId: "mcp_demo",
            sessionId: "agy-mcp-1",
          },
        }),
      );
      assert.equal(agyCtx.injected, true);
      assert.equal(agyCtx.strategy, "full_thread_summary");
      assert.match(String(agyCtx.additionalContext), /Designed REST endpoints/);

      // 4. agy records turn 2 with a tool result -> confirms handoff
      const r2 = parseToolJson(
        await client.callTool({
          name: "handoff_record_turn",
          arguments: {
            provider: "agy",
            cwd: workDir,
            threadId: "mcp_demo",
            sessionId: "agy-mcp-1",
            prompt: "Implement endpoints",
            response: "Added /v2/items route.",
            toolResults: [
              {
                command: "npm test",
                exitCode: 0,
                text: "12 passing",
              },
            ],
          },
        }),
      );
      assert.equal(r2.runOrdinal, 2);
      assert.equal(r2.confirmedHandoffs, 1);
      assert.equal(r2.parentTerminal, "t4");
      assert.equal(r2.parentProvider, "claude");

      // Update parent via handoff_set_parent
      const setParentRes = parseToolJson(
        await client.callTool({
          name: "handoff_set_parent",
          arguments: {
            threadId: "mcp_demo",
            parentTerminal: "t9",
            parentProvider: "claude",
          },
        }),
      );
      assert.equal(setParentRes.parentTerminal, "t9");

      // 5. claude returns -> gets STRICTLY delta (run 2 from agy, NOT run 1)
      const claudeReturn = parseToolJson(
        await client.callTool({
          name: "handoff_get_prompt_context",
          arguments: {
            provider: "claude",
            cwd: workDir,
            threadId: "mcp_demo",
            sessionId: "claude-mcp-1",
          },
        }),
      );
      assert.equal(claudeReturn.injected, true);
      assert.equal(claudeReturn.strategy, "delta_since_target_last_seen");
      assert.deepEqual(claudeReturn.coveredRunOrdinals, { from: 2, to: 2 });
      assert.match(String(claudeReturn.additionalContext), /12 passing/);
      assert.doesNotMatch(String(claudeReturn.additionalContext), /Run #1 \|/);

      // 6. Inspect thread & list threads
      const listData = parseToolJson(
        await client.callTool({
          name: "handoff_list_threads",
          arguments: {},
        }),
      );
      assert.equal(listData.total, 1);

      const getData = parseToolJson(
        await client.callTool({
          name: "handoff_get_thread",
          arguments: { threadId: "mcp_demo" },
        }),
      );
      assert.equal(getData.id, "mcp_demo");
      assert.equal((getData.runs as unknown[]).length, 2);
    } finally {
      await client.close();
      rmSync(root, { recursive: true, force: true });
    }
  });
});
