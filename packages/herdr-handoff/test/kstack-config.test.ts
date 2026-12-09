import assert from "node:assert/strict";
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { after, describe, it } from "node:test";
import { resolveSplicedockUrl } from "../src/splicedock-client.js";
import {
  kstackConfigPath,
  parseKstackEnvFile,
  readKstackValue,
  requireKstackValue,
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

describe("resolveSplicedockUrl", () => {
  it("HERDR_HANDOFF_SPLICEDOCK_URL override is used as-is", () => {
    const { file, env } = tmpConfig();
    assert.equal(
      resolveSplicedockUrl({ env: { ...env, HERDR_HANDOFF_SPLICEDOCK_URL: "http://127.0.0.1:9/mcp" }, file }),
      "http://127.0.0.1:9/mcp",
    );
  });

  it("SPLICEDOCK_MCP_URL override is used as-is", () => {
    const { file, env } = tmpConfig();
    assert.equal(
      resolveSplicedockUrl({ env: { ...env, SPLICEDOCK_MCP_URL: "http://127.0.0.1:9/mcp?x=1" }, file }),
      "http://127.0.0.1:9/mcp?x=1",
    );
  });

  it("KSTACK_SPLICEDOCK_URL from file gets ?profile=workspace appended", () => {
    const { file, env } = tmpConfig("KSTACK_SPLICEDOCK_URL=https://splicedock.example.invalid/mcp\n");
    assert.equal(
      resolveSplicedockUrl({ env, file }),
      "https://splicedock.example.invalid/mcp?profile=workspace",
    );
  });

  it("throws naming KSTACK_SPLICEDOCK_URL when unset", () => {
    const { file, env } = tmpConfig();
    assert.throws(
      () => resolveSplicedockUrl({ env, file }),
      (err: unknown) => err instanceof Error && err.message.includes("KSTACK_SPLICEDOCK_URL"),
    );
  });
});
