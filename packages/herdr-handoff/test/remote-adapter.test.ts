import assert from "node:assert/strict";
import { chmodSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, beforeEach, describe, it } from "node:test";
import { CodexCliAdapter } from "../src/adapters/codex.js";

/**
 * Drives the real adapter through a fake `ssh` that just runs the remote
 * command with `sh -c`, against a fake `codex` in the "host's" ~/.local/bin.
 */
describe("CodexCliAdapter over HERDR_HANDOFF_REMOTE_SSH", () => {
  let dir: string;
  const saved: Record<string, string | undefined> = {};
  const keys = ["HOME", "PATH", "HERDR_HANDOFF_REMOTE_SSH", "HERDR_HANDOFF_SSH_BIN"];

  beforeEach(() => {
    for (const k of keys) saved[k] = process.env[k];
    dir = mkdtempSync(join(tmpdir(), "remote-adapter-"));
    mkdirSync(join(dir, "home", ".local", "bin"), { recursive: true });
    mkdirSync(join(dir, "work"), { recursive: true });
    const codex = join(dir, "home", ".local", "bin", "codex");
    writeFileSync(
      codex,
      `#!/bin/sh
cat > "${dir}/prompt.txt"
pwd > "${dir}/cwd.txt"
echo '{"type":"thread.started","thread_id":"sess-1"}'
echo '{"type":"item.completed","item":{"id":"i1","type":"agent_message","text":"pong"}}'
echo '{"type":"turn.completed"}'
`,
    );
    chmodSync(codex, 0o755);
    const ssh = join(dir, "fake-ssh");
    writeFileSync(
      ssh,
      `#!/bin/sh
for last; do :; done
exec sh -c "$last"
`,
    );
    chmodSync(ssh, 0o755);
    process.env.HOME = join(dir, "home");
    process.env.PATH = "/usr/bin:/bin";
    process.env.HERDR_HANDOFF_REMOTE_SSH = "main-host";
    process.env.HERDR_HANDOFF_SSH_BIN = ssh;
  });

  afterEach(() => {
    for (const k of keys) {
      if (saved[k] === undefined) delete process.env[k];
      else process.env[k] = saved[k];
    }
    rmSync(dir, { recursive: true, force: true });
  });

  it("runs the turn on the remote host and parses its events", async () => {
    const res = await new CodexCliAdapter().executeTurn({
      threadId: "t1",
      cwd: join(dir, "work"),
      nativeSessionId: null,
      userPrompt: "ping",
      effectivePrompt: "ping please",
      timeoutMs: 20_000,
    });
    assert.equal(res.outcome, "accepted_completed", res.error);
    assert.equal(res.assistantText, "pong");
    assert.equal(res.nativeSessionId, "sess-1");
    assert.equal(readFileSync(join(dir, "prompt.txt"), "utf8"), "ping please");
    assert.equal(readFileSync(join(dir, "cwd.txt"), "utf8").trim(), join(dir, "work"));
  });

  it("reports a missing remote CLI as rejected_before_acceptance", async () => {
    rmSync(join(dir, "home", ".local", "bin", "codex"));
    const res = await new CodexCliAdapter().executeTurn({
      threadId: "t1",
      cwd: join(dir, "work"),
      nativeSessionId: null,
      userPrompt: "ping",
      effectivePrompt: "ping",
      timeoutMs: 20_000,
    });
    assert.equal(res.outcome, "rejected_before_acceptance");
  });
});
