import assert from "node:assert/strict";
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { after, describe, it } from "node:test";
import { projectRoots } from "../src/projects.js";
import { resolveSplicedockUrl } from "../src/splicedock.js";

const dirs: string[] = [];

function tmpConfig(content?: string): { file: string; env: Record<string, string> } {
  const xdg = mkdtempSync(join(tmpdir(), "kstack-ep-"));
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

describe("resolveSplicedockUrl", () => {
  it("WORK_SPLICEDOCK_URL override is used as-is", () => {
    const { file, env } = tmpConfig();
    assert.equal(
      resolveSplicedockUrl({ env: { ...env, WORK_SPLICEDOCK_URL: "http://127.0.0.1:9/mcp" }, file }),
      "http://127.0.0.1:9/mcp",
    );
  });

  it("KSTACK_SPLICEDOCK_URL gets ?profile=workspace appended", () => {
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

describe("projectRoots", () => {
  it("skips the NAS root when KSTACK_NAS_CODE_ROOT is unset", () => {
    const { file, env } = tmpConfig();
    const roots = projectRoots({ env: env, file });
    assert.deepEqual(
      roots.map((r) => r.source),
      ["local"],
    );
  });

  it("includes KSTACK_NAS_CODE_ROOT as source nas", () => {
    const { file, env } = tmpConfig("KSTACK_NAS_CODE_ROOT=/mnt/nas/code\n");
    const roots = projectRoots({ env: env, file });
    assert.deepEqual(roots.find((r) => r.source === "nas"), { dir: "/mnt/nas/code", source: "nas" });
  });

  it("WORK_PROJECT_ROOTS entries are nas only when under KSTACK_NAS_CODE_ROOT", () => {
    const { file, env } = tmpConfig();
    const roots = projectRoots({
      env: {
        ...env,
        WORK_PROJECT_ROOTS: "/mnt/nas/code:/srv/elsewhere",
        KSTACK_NAS_CODE_ROOT: "/mnt/nas/code",
      },
      file,
    });
    assert.deepEqual(roots, [
      { dir: "/mnt/nas/code", source: "nas" },
      { dir: "/srv/elsewhere", source: "local" },
    ]);
  });
});
