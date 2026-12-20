import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { planCliLaunch, shellQuote } from "../src/cli-launch.js";

const base = {
  name: "codex",
  envVar: "X_BIN",
  args: ["exec", "--json", "-C", "/work/my repo", "-"],
  cwd: "/work/my repo",
  home: "/nonexistent-home",
};

describe("shellQuote", () => {
  it("wraps in single quotes and escapes embedded quotes", () => {
    assert.equal(shellQuote("a b"), "'a b'");
    assert.equal(shellQuote("it's"), "'it'\\''s'");
    assert.equal(shellQuote(""), "''");
  });
});

describe("planCliLaunch (local)", () => {
  it("runs the CLI directly in the requested cwd", () => {
    const p = planCliLaunch({ ...base, env: { PATH: "/usr/bin" } });
    assert.equal(p.remote, false);
    assert.equal(p.command, "codex");
    assert.deepEqual(p.args, base.args);
    assert.equal(p.cwd, base.cwd);
    assert.match(String(p.env.PATH), /\.local\/bin/);
  });

  it("honours the env override and an explicit bin", () => {
    assert.equal(
      planCliLaunch({ ...base, env: { X_BIN: "/opt/c" } }).command,
      "/opt/c",
    );
    assert.equal(
      planCliLaunch({ ...base, env: { X_BIN: "/opt/c" }, explicitBin: "/x/c" }).command,
      "/x/c",
    );
  });
});

describe("planCliLaunch (remote over ssh)", () => {
  const env = { HERDR_HANDOFF_REMOTE_SSH: "main-host", PATH: "/usr/bin" };

  it("wraps the CLI in ssh, cds on the host and does not set a local cwd", () => {
    const p = planCliLaunch({ ...base, env });
    assert.equal(p.remote, true);
    assert.equal(p.command, "ssh");
    assert.equal(p.cwd, undefined);
    assert.deepEqual(p.args.slice(0, 5), [
      "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "main-host",
    ]);
    const remoteCmd = p.args[p.args.length - 1];
    assert.equal(
      remoteCmd,
      `cd '/work/my repo' && PATH="$HOME/.local/bin:$PATH" exec 'codex' 'exec' '--json' '-C' '/work/my repo' '-'`,
    );
  });

  it("uses the bare name on the host, ignoring a local ~/.local/bin copy", () => {
    const p = planCliLaunch({ ...base, env });
    assert.match(p.args[p.args.length - 1], /exec 'codex' /);
  });

  it("passes a custom ssh binary and config file", () => {
    const p = planCliLaunch({
      ...base,
      env: { ...env, HERDR_HANDOFF_SSH_BIN: "/opt/ssh", HERDR_HANDOFF_SSH_CONFIG: "/etc/h/ssh_config" },
    });
    assert.equal(p.command, "/opt/ssh");
    assert.deepEqual(p.args.slice(0, 2), ["-F", "/etc/h/ssh_config"]);
  });

  it("quotes shell metacharacters in cwd and args", () => {
    const p = planCliLaunch({
      ...base,
      cwd: "/w/$(rm -rf x);'",
      args: ["a;b", "$HOME"],
      env,
    });
    const remoteCmd = p.args[p.args.length - 1];
    assert.ok(remoteCmd.startsWith(`cd '/w/$(rm -rf x);'\\''' && `));
    assert.ok(remoteCmd.endsWith(` 'a;b' '$HOME'`));
  });

  it("rejects a target that could be read as an ssh option", () => {
    assert.throws(
      () => planCliLaunch({ ...base, env: { HERDR_HANDOFF_REMOTE_SSH: "-oProxyCommand=x" } }),
      /HERDR_HANDOFF_REMOTE_SSH/,
    );
    assert.throws(
      () => planCliLaunch({ ...base, env: { HERDR_HANDOFF_REMOTE_SSH: "a b" } }),
      /HERDR_HANDOFF_REMOTE_SSH/,
    );
  });

  it("treats an empty target as local", () => {
    const p = planCliLaunch({ ...base, env: { HERDR_HANDOFF_REMOTE_SSH: "" } });
    assert.equal(p.remote, false);
  });
});
