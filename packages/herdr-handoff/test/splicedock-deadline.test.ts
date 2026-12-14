import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import {
  createServer,
  type IncomingMessage,
  type Server,
  type ServerResponse,
} from "node:http";
import type { AddressInfo } from "node:net";
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { after, before, describe, it } from "node:test";
import { fileURLToPath } from "node:url";
import { encodeClaudeProjectDir } from "../src/adapters/claude.js";
import { SplicedockHookClient } from "../src/splicedock-client.js";

interface Call {
  tool: string;
  args: Record<string, unknown>;
}

interface FakeSplicedock {
  url: string;
  calls: Call[];
  /** Per-tool response delay in ms; `Infinity` = never answer. */
  delays: Record<string, number>;
  close(): Promise<void>;
}

async function startFakeSplicedock(): Promise<FakeSplicedock> {
  const calls: Call[] = [];
  const delays: Record<string, number> = {};
  const server: Server = createServer(
    (req: IncomingMessage, res: ServerResponse) => {
      const chunks: Buffer[] = [];
      req.on("data", (c: Buffer) => chunks.push(c));
      req.on("end", () => {
        const body = JSON.parse(Buffer.concat(chunks).toString("utf8")) as {
          params: { name: string; arguments: Record<string, unknown> };
        };
        const tool = body.params.name;
        calls.push({ tool, args: body.params.arguments });
        const delay = delays[tool] ?? 0;
        if (delay === Infinity) return; // hang forever
        const payload =
          tool === "herdr_handoff__handoff_get_prompt_context"
            ? { injected: true, additionalContext: "CTX" }
            : { threadId: "thr_1", runOrdinal: calls.length };
        setTimeout(() => {
          res.writeHead(200, { "Content-Type": "application/json" });
          res.end(
            JSON.stringify({
              jsonrpc: "2.0",
              id: 1,
              result: { content: [{ type: "text", text: JSON.stringify(payload) }] },
            }),
          );
        }, delay);
      });
    },
  );
  await new Promise<void>((r) => server.listen(0, "127.0.0.1", r));
  const { port } = server.address() as AddressInfo;
  return {
    url: `http://127.0.0.1:${port}/mcp`,
    calls,
    delays,
    close: () =>
      new Promise<void>((r) => {
        server.closeAllConnections();
        server.close(() => r());
      }),
  };
}

const RECORD = "herdr_handoff__handoff_record_turn";
const LOOKUP = "herdr_handoff__handoff_get_prompt_context";

function writeClaudeLog(claudeHome: string, cwd: string, runs: number): string {
  const dir = join(claudeHome, "projects", encodeClaudeProjectDir(cwd));
  mkdirSync(dir, { recursive: true });
  const logPath = join(dir, "sess-1.jsonl");
  const lines: string[] = [];
  for (let i = 1; i <= runs; i++) {
    const ts = (s: number) =>
      `2026-12-08T22:${String(i).padStart(2, "0")}:${String(s).padStart(2, "0")}Z`;
    lines.push(
      JSON.stringify({
        type: "user",
        uuid: `u${i}`,
        sessionId: "sess-1",
        timestamp: ts(1),
        message: { role: "user", content: `prompt ${i}` },
      }),
      JSON.stringify({
        type: "assistant",
        uuid: `a${i}`,
        sessionId: "sess-1",
        timestamp: ts(5),
        message: { role: "assistant", content: [{ type: "text", text: `answer ${i}` }] },
      }),
    );
  }
  writeFileSync(logPath, lines.join("\n") + "\n", "utf8");
  return logPath;
}

describe("Splicedock hook deadline", () => {
  let root: string;
  let fake: FakeSplicedock;
  let seq = 0;

  before(() => {
    root = mkdtempSync(join(tmpdir(), "herdr-deadline-"));
  });
  after(() => {
    rmSync(root, { recursive: true, force: true });
  });

  async function fixture(runs: number) {
    fake = await startFakeSplicedock();
    const n = ++seq;
    const workDir = join(root, `repo${n}`);
    mkdirSync(workDir, { recursive: true });
    const claudeHome = join(root, `claude${n}`);
    const logPath = writeClaudeLog(claudeHome, workDir, runs);
    const stateDir = join(root, `state${n}`);
    const client = (extra: Record<string, unknown> = {}) =>
      new SplicedockHookClient({
        url: fake.url,
        token: "test-token",
        stateDir,
        discovery: { claudeHome, codexHome: join(root, "no-codex") },
        ...extra,
      });
    return { workDir, logPath, stateDir, client };
  }

  const recorded = () =>
    fake.calls.filter((c) => c.tool === RECORD).map((c) => c.args.prompt as string);
  const lookups = () => fake.calls.filter((c) => c.tool === LOOKUP).length;

  it("fast path unchanged: pushes the backlog then injects context", async () => {
    const f = await fixture(2);
    try {
      const res = await f
        .client({ deadlineMs: 3_500 })
        .handlePromptSubmit("codex", { cwd: f.workDir, session_id: "s" });
      assert.equal(res.injected, true);
      assert.equal(res.additionalContext, "CTX");
      assert.deepEqual(recorded(), ["prompt 1", "prompt 2"]);
      assert.equal(lookups(), 1);
    } finally {
      await fake.close();
    }
  });

  it("slow server: prompt hook settles within the deadline", async () => {
    const f = await fixture(3);
    fake.delays[RECORD] = Infinity;
    fake.delays[LOOKUP] = Infinity;
    try {
      const t0 = Date.now();
      await f
        .client({ deadlineMs: 600 })
        .handlePromptSubmit("codex", { cwd: f.workDir, session_id: "s" })
        .catch(() => undefined);
      const elapsed = Date.now() - t0;
      assert.ok(elapsed < 1_100, `took ${elapsed}ms, deadline was 600ms`);
    } finally {
      await fake.close();
    }
  });

  it("slow server: stop hook settles within the deadline", async () => {
    const f = await fixture(3);
    fake.delays[RECORD] = Infinity;
    try {
      const t0 = Date.now();
      await f
        .client({ deadlineMs: 600 })
        .handleStop("claude", { cwd: f.workDir, transcript_path: f.logPath })
        .catch(() => undefined);
      const elapsed = Date.now() - t0;
      assert.ok(elapsed < 1_100, `took ${elapsed}ms, deadline was 600ms`);
    } finally {
      await fake.close();
    }
  });

  it("backlog is capped per invocation, lookup still runs, rest is kept without duplicates", async () => {
    const f = await fixture(7);
    try {
      const first = await f
        .client({ deadlineMs: 3_500, maxBacklogPush: 3 })
        .handlePromptSubmit("codex", { cwd: f.workDir, session_id: "s" });
      assert.equal(first.injected, true);
      assert.equal(recorded().length, 3);
      assert.equal(lookups(), 1);

      for (let i = 0; i < 3; i++) {
        await f
          .client({ deadlineMs: 3_500, maxBacklogPush: 3 })
          .handlePromptSubmit("codex", { cwd: f.workDir, session_id: "s" });
      }
      const all = recorded();
      assert.equal(all.length, 7, "every run pushed exactly once");
      assert.equal(new Set(all).size, 7, "no duplicate pushes");
    } finally {
      await fake.close();
    }
  });

  it("backlog + slow responses: lookup is still done and unpushed runs are kept", async () => {
    const f = await fixture(5);
    fake.delays[RECORD] = 1_500;
    try {
      const t0 = Date.now();
      const res = await f
        .client({ deadlineMs: 2_500, lookupReserveMs: 1_500, maxBacklogPush: 5 })
        .handlePromptSubmit("codex", { cwd: f.workDir, session_id: "s" });
      const elapsed = Date.now() - t0;
      assert.equal(res.injected, true, "lookup result must still be returned");
      assert.equal(lookups(), 1);
      assert.ok(elapsed < 2_800, `took ${elapsed}ms, deadline was 2500ms`);
      assert.ok(recorded().length <= 1, "push must not consume the lookup budget");

      // Server recovers: a later invocation drains the backlog.
      fake.delays[RECORD] = 0;
      fake.calls.length = 0;
      for (let i = 0; i < 3; i++) {
        await f
          .client({ deadlineMs: 3_500, maxBacklogPush: 3 })
          .handlePromptSubmit("codex", { cwd: f.workDir, session_id: "s" });
      }
      assert.equal(new Set(recorded()).size, recorded().length, "no duplicate pushes");
      assert.equal(recorded().length, 5, "aborted run was left unsynced and retried");
    } finally {
      await fake.close();
    }
  });

  it("stop path: pushes what fits in the deadline and leaves the rest for next time", async () => {
    const f = await fixture(6);
    fake.delays[RECORD] = 400;
    try {
      const t0 = Date.now();
      const res = await f
        .client({ deadlineMs: 1_300 })
        .handleStop("claude", { cwd: f.workDir, transcript_path: f.logPath });
      const elapsed = Date.now() - t0;
      assert.ok(elapsed < 1_700, `took ${elapsed}ms, deadline was 1300ms`);
      assert.ok(res.pushedRuns >= 1 && res.pushedRuns < 6, `pushed ${res.pushedRuns}`);

      fake.delays[RECORD] = 0;
      const before = recorded().length;
      const rest = await f
        .client({ deadlineMs: 3_500 })
        .handleStop("claude", { cwd: f.workDir, transcript_path: f.logPath });
      assert.equal(rest.pushedRuns + res.pushedRuns, 6);
      assert.ok(recorded().length - before >= rest.pushedRuns);
    } finally {
      await fake.close();
    }
  });

  describe("cli process safety net", () => {
    const cli = fileURLToPath(new URL("../src/cli.js", import.meta.url));

    function runCli(
      env: Record<string, string>,
      args: string[],
      closeStdin: boolean,
    ): Promise<{ code: number | null; ms: number; stdout: string }> {
      return new Promise((resolve, reject) => {
        const t0 = Date.now();
        const child = spawn(process.execPath, [cli, ...args], {
          env: { ...process.env, ...env },
          stdio: ["pipe", "pipe", "ignore"],
        });
        let stdout = "";
        child.stdout.on("data", (d: Buffer) => (stdout += d.toString()));
        const guard = setTimeout(() => {
          child.kill("SIGKILL");
          reject(new Error("cli did not exit by itself"));
        }, 6_000);
        child.on("exit", (code) => {
          clearTimeout(guard);
          resolve({ code, ms: Date.now() - t0, stdout });
        });
        if (closeStdin) child.stdin.end("{}");
      });
    }

    it("hanging Splicedock: exits 0 within deadline + grace, nothing on stdout", async () => {
      const f = await fixture(0);
      fake.delays[LOOKUP] = Infinity;
      try {
        const r = await runCli(
          { SPLICEDOCK_MCP_TOKEN: "t", HOME: root },
          [
            "hook", "--splicedock", "--provider", "claude", "--event", "prompt",
            "--splicedock-url", fake.url, "--state-dir", f.stateDir,
            "--cwd", f.workDir, "--deadline-ms", "400",
          ],
          true,
        );
        assert.equal(r.code, 0);
        assert.equal(r.stdout, "");
        assert.ok(r.ms < 2_500, `took ${r.ms}ms`);
      } finally {
        await fake.close();
      }
    });

    it("stalled stdin: hard timer exits 0 instead of waiting for the harness kill", async () => {
      const f = await fixture(0);
      try {
        const r = await runCli(
          { SPLICEDOCK_MCP_TOKEN: "t", HOME: root, HERDR_HANDOFF_HOOK_DEADLINE_MS: "300" },
          [
            "hook", "--splicedock", "--provider", "claude", "--event", "stop",
            "--splicedock-url", fake.url, "--state-dir", f.stateDir, "--cwd", f.workDir,
          ],
          false,
        );
        assert.equal(r.code, 0);
        assert.equal(r.stdout, "");
        assert.ok(r.ms < 2_500, `took ${r.ms}ms`);
      } finally {
        await fake.close();
      }
    });

    it("agy provider gets {} from the safety net", async () => {
      const f = await fixture(0);
      try {
        const r = await runCli(
          { SPLICEDOCK_MCP_TOKEN: "t", HOME: root },
          [
            "hook", "--splicedock", "--provider", "agy", "--event", "prompt",
            "--splicedock-url", fake.url, "--state-dir", f.stateDir,
            "--cwd", f.workDir, "--deadline-ms", "300",
          ],
          false,
        );
        assert.equal(r.code, 0);
        assert.equal(r.stdout.trim(), "{}");
      } finally {
        await fake.close();
      }
    });
  });
});
