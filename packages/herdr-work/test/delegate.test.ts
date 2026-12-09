import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { delegate, workerName } from "../src/delegate.js";
import type { HcPort, Route, RouterPort } from "../src/ports.js";

type RunArgs = Parameters<HcPort["run"]>[0];

function deps(route: Route) {
  const runs: RunArgs[] = [];
  const router: RouterPort = { route: async () => route };
  const hc = { run: async (a: RunArgs) => (runs.push(a), { address: "t9" }) } as unknown as HcPort;
  return { runs, d: { router, hc, currentHost: "main-host", templateDir: "/nonexistent" } };
}

describe("delegate", () => {
  it("launches the worker with the routed model and effort, child of the caller", async () => {
    const { runs, d } = deps({
      target: { provider: "claude", template: "claude", model: "claude-sonnet-5-5", effort: "medium" },
    });
    const res = await delegate(d, { text: "Write parser tests", parentTask: "bd-42", cwd: "/w", parentTerminal: "t3" });
    assert.equal(res.address, "t9");
    assert.equal(res.launch, "argv");
    assert.equal(res.model, "claude-sonnet-5-5");
    const run = runs[0]!;
    assert.equal(run.parent, "t3");
    assert.equal(run.outliveParent, false);
    assert.equal(run.labels["herdr.parent-task"], "bd-42");
    assert.equal(run.labels["herdr.effort"], "medium");
    assert.ok(run.argv!.includes("--model"));
    assert.ok(run.argv!.includes("--effort"));
    assert.equal(run.argv!.at(-1), "Write parser tests");
  });

  it("falls back to the plain template without model or effort", async () => {
    const { runs, d } = deps({ target: { provider: "pi", template: "pi" } });
    const res = await delegate(d, { text: "x", parentTask: "bd-1", cwd: "/w" });
    assert.equal(res.launch, "template");
    assert.equal(runs[0]!.argv, undefined);
    assert.equal(runs[0]!.parent, undefined);
  });

  it("rejects a missing parent task", async () => {
    const { d } = deps({ target: { provider: "pi", template: "pi" } });
    await assert.rejects(delegate(d, { text: "x", parentTask: "", cwd: "/w" }), /--parent/);
  });
});

describe("workerName", () => {
  it("is a valid hc name", () => {
    const n = workerName("herdr-work-abc.12", "Write ALL the tests for the parser module, please!");
    assert.match(n, /^[a-z0-9_-]{1,32}$/);
    assert.ok(n.startsWith("s-herdr-work-abc-12"));
  });
});
