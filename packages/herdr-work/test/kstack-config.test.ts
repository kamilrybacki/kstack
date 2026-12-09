import assert from "node:assert/strict";
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { after, describe, it } from "node:test";
import {
  kstackConfigPath,
  parseKstackEnvFile,
  readKstackValue,
  requireKstackValue,
  resolveMainHost,
} from "../src/kstack-config.js";

const dirs: string[] = [];

/** Temp XDG_CONFIG_HOME; writes kstack/env only when `content` is given. */
function tmpConfig(content?: string): { file: string; env: Record<string, string> } {
  const xdg = mkdtempSync(join(tmpdir(), "kstack-cfg-"));
  dirs.push(xdg);
  const file = join(xdg, "kstack", "env");
  if (content !== undefined) {
    mkdirSync(join(xdg, "kstack"), { recursive: true });
    writeFileSync(file, content);
  }
  return { file, env: { XDG_CONFIG_HOME: xdg } };
}

after(() => {
  for (const d of dirs) rmSync(d, { recursive: true, force: true });
});

describe("parseKstackEnvFile", () => {
  it("parses KEY=VALUE and skips comments and blank lines", () => {
    const parsed = parseKstackEnvFile("# comment\n\nA=1\n  B = two  \n# B=ignored\n");
    assert.deepEqual(parsed, { A: "1", B: "two" });
  });

  it("strips matching single and double quotes, keeps mismatched ones", () => {
    const parsed = parseKstackEnvFile(`X="a b"\nY='c'\nZ="mismatch'\n`);
    assert.deepEqual(parsed, { X: "a b", Y: "c", Z: `"mismatch'` });
  });

  it("splits on the first = only, so values may contain =", () => {
    const parsed = parseKstackEnvFile("URL=https://h.example.invalid/mcp?x=1");
    assert.equal(parsed.URL, "https://h.example.invalid/mcp?x=1");
  });

  it("ignores lines without =", () => {
    assert.deepEqual(parseKstackEnvFile("garbage\nA=1\r\n"), { A: "1" });
  });
});

describe("kstackConfigPath", () => {
  it("uses XDG_CONFIG_HOME when set", () => {
    assert.equal(kstackConfigPath({ XDG_CONFIG_HOME: "/x/cfg" }), join("/x/cfg", "kstack", "env"));
  });
});

describe("readKstackValue", () => {
  it("env wins over file", () => {
    const { file, env } = tmpConfig("KSTACK_MAIN_HOST=file-host\n");
    assert.equal(readKstackValue("KSTACK_MAIN_HOST", { env: { ...env, KSTACK_MAIN_HOST: "env-host" }, file }), "env-host");
  });

  it("falls back to file when env is unset or empty", () => {
    const { file, env } = tmpConfig("KSTACK_MAIN_HOST=main-host\n");
    assert.equal(readKstackValue("KSTACK_MAIN_HOST", { env, file }), "main-host");
    assert.equal(
      readKstackValue("KSTACK_MAIN_HOST", { env: { ...env, KSTACK_MAIN_HOST: "  " }, file }),
      "main-host",
    );
  });

  it("returns undefined for a missing key or missing file, without throwing", () => {
    const { file, env } = tmpConfig();
    assert.equal(readKstackValue("KSTACK_NOPE", { env, file }), undefined);
  });
});

describe("requireKstackValue", () => {
  it("throws an error naming the key and the file path when missing", () => {
    const { file, env } = tmpConfig("OTHER=1\n");
    assert.throws(
      () => requireKstackValue("KSTACK_SPLICEDOCK_URL", { env, file }),
      (err: unknown) =>
        err instanceof Error &&
        err.message.includes("KSTACK_SPLICEDOCK_URL") &&
        err.message.includes(file),
    );
  });
});

describe("resolveMainHost", () => {
  it("WORK_HOST wins over KSTACK_MAIN_HOST", () => {
    const { file, env } = tmpConfig("KSTACK_MAIN_HOST=main-host\n");
    assert.equal(resolveMainHost({ env: { ...env, WORK_HOST: "override-host" }, file }), "override-host");
  });

  it("uses KSTACK_MAIN_HOST from env or file", () => {
    const { file, env } = tmpConfig("KSTACK_MAIN_HOST=main-host\n");
    assert.equal(resolveMainHost({ env, file }), "main-host");
    assert.equal(
      resolveMainHost({ env: { ...env, KSTACK_MAIN_HOST: "env-host" }, file }),
      "env-host",
    );
  });

  it("throws naming KSTACK_MAIN_HOST and the file when neither is set", () => {
    const { file, env } = tmpConfig();
    assert.throws(
      () => resolveMainHost({ env, file }),
      (err: unknown) =>
        err instanceof Error && err.message.includes("KSTACK_MAIN_HOST") && err.message.includes(file),
    );
  });
});
