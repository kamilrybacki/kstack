import assert from "node:assert/strict";
import { chmodSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { delimiter, join } from "node:path";
import { describe, it } from "node:test";
import { cliSpawnEnv, resolveCliBin } from "../src/cli-bin.js";

describe("resolveCliBin", () => {
  it("prefers the env override", () => {
    assert.equal(
      resolveCliBin("codex", "X_BIN", { X_BIN: "/opt/custom/codex" }, "/nonexistent"),
      "/opt/custom/codex",
    );
  });

  it("uses an executable ~/.local/bin/<name> when PATH lacks it", () => {
    const home = mkdtempSync(join(tmpdir(), "cli-bin-"));
    try {
      mkdirSync(join(home, ".local", "bin"), { recursive: true });
      const bin = join(home, ".local", "bin", "codex");
      writeFileSync(bin, "#!/bin/sh\n");
      chmodSync(bin, 0o755);
      assert.equal(resolveCliBin("codex", "X_BIN", {}, home), bin);
    } finally {
      rmSync(home, { recursive: true, force: true });
    }
  });

  it("ignores a non-executable local file and falls back to the bare name", () => {
    const home = mkdtempSync(join(tmpdir(), "cli-bin-"));
    try {
      mkdirSync(join(home, ".local", "bin"), { recursive: true });
      writeFileSync(join(home, ".local", "bin", "codex"), "x");
      assert.equal(resolveCliBin("codex", "X_BIN", {}, home), "codex");
    } finally {
      rmSync(home, { recursive: true, force: true });
    }
  });

  it("falls back to the bare name when nothing is installed locally", () => {
    assert.equal(resolveCliBin("codex", "X_BIN", {}, "/nonexistent"), "codex");
  });
});

describe("cliSpawnEnv", () => {
  it("appends ~/.local/bin and the node dir, keeping existing order and other vars", () => {
    const env = cliSpawnEnv({ PATH: "/usr/bin", FOO: "1" }, "/home/u", "/opt/node/bin/node");
    assert.equal(env.FOO, "1");
    assert.equal(
      env.PATH,
      ["/usr/bin", "/home/u/.local/bin", "/opt/node/bin"].join(delimiter),
    );
  });

  it("does not duplicate entries already on PATH", () => {
    const env = cliSpawnEnv(
      { PATH: ["/home/u/.local/bin", "/usr/bin"].join(delimiter) },
      "/home/u",
      "/usr/bin/node",
    );
    assert.equal(env.PATH, ["/home/u/.local/bin", "/usr/bin"].join(delimiter));
  });

  it("builds a PATH even when none was set", () => {
    const env = cliSpawnEnv({}, "/home/u", "/opt/node/bin/node");
    assert.equal(env.PATH, ["/home/u/.local/bin", "/opt/node/bin"].join(delimiter));
  });
});
