import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { HandoffError, handoff, handoffMessage, terminalsOf } from "../src/handoff.js";
import { ORCH_SPACE_ID, type AppSpace, type HcPort, type TermInfo } from "../src/ports.js";

const term = (address: string, status: string | null, over: Partial<TermInfo> = {}): TermInfo => ({
  address, name: null, state: "live", status, turn: 1, exitCode: null, agent: "claude-code", cwd: null, parent: null, ...over,
});
const space = (id: string, name: string, folder: string, terms: string[] = []): AppSpace => ({
  id, name, folder,
  tabs: terms.map((t, i) => ({ id: `tb${i}`, name: "t", root: { id: "r", type: "row", children: [{ id: `p${i}`, type: "block", content: { terminal: t } }] } })),
});

function fixture(terms: TermInfo[], spaces: AppSpace[], opts: { attachFails?: boolean } = {}) {
  const calls = {
    send: [] as Array<{ address: string; text: string; ifStatus?: string }>,
    run: [] as Array<Record<string, unknown>>,
    attach: [] as Array<Record<string, unknown>>,
  };
  const hc = {
    list: async () => terms,
    appSpaces: async () => spaces,
    send: async (address: string, text: string, o?: { ifStatus?: "idle" | "working" }) => {
      calls.send.push({ address, text, ...(o?.ifStatus ? { ifStatus: o.ifStatus } : {}) });
    },
    run: async (a: Record<string, unknown>) => { calls.run.push(a); return { address: "tORCH", firstMessageSent: true }; },
    attachToSpace: async (a: Record<string, unknown>) => {
      calls.attach.push(a);
      if (opts.attachFails) throw new Error("doc conflict");
      return "◈ Orchestrator · o";
    },
  } as unknown as HcPort;
  return { calls, deps: { hc, home: "/home/u" } };
}

const orch = (terms: string[] = [], folder = "/code") => space(ORCH_SPACE_ID, "◈ Orchestrator", folder, terms);
const alpha = space("spA", "Alpha", "/code/alpha", ["tA"]);

async function err(p: Promise<unknown>): Promise<HandoffError> {
  try { await p; } catch (e) { assert.ok(e instanceof HandoffError, String(e)); return e; }
  throw new assert.AssertionError({ message: "expected HandoffError" });
}

describe("handoffMessage", () => {
  it("puts a parseable header before the task", () => {
    assert.equal(handoffMessage({ task: "  fix x  " }), "[work handoff] kind=start\nfix x");
    assert.equal(
      handoffMessage({ task: "fix x", kind: "delegate", from: "t5", reply: true }),
      "[work handoff] kind=delegate from=t5 reply=yes\nfix x",
    );
  });

  it("drops reply without a sender", () => {
    assert.equal(handoffMessage({ task: "x", reply: true }), "[work handoff] kind=start\nx");
  });
});

describe("terminalsOf", () => {
  it("lists the terminals pinned in a space's tabs", () => {
    assert.deepEqual(terminalsOf(orch(["t1", "t2"])), ["t1", "t2"]);
    assert.deepEqual(terminalsOf({ ...orch(), tabs: [{ id: "x", name: "", root: undefined as never }] }), []);
  });
});

describe("handoff to a live orchestrator", () => {
  it("appends to an idle orchestrator with --if idle", async () => {
    const f = fixture([term("t1", "idle"), term("tA", "idle")], [orch(["t1"]), alpha]);
    const r = await handoff(f.deps, { task: "do x", from: "t9" });
    assert.deepEqual(r, { action: "append", terminal: "t1", space: ORCH_SPACE_ID, status: "idle" });
    assert.deepEqual(f.calls.send, [{ address: "t1", text: "[work handoff] kind=start from=t9\ndo x", ifStatus: "idle" }]);
    assert.equal(f.calls.run.length, 0);
  });

  it("appends to a done orchestrator without a guard", async () => {
    const f = fixture([term("t1", "done")], [orch(["t1"])]);
    const r = await handoff(f.deps, { task: "do x" });
    assert.equal(r.action, "append");
    assert.deepEqual(f.calls.send, [{ address: "t1", text: "[work handoff] kind=start\ndo x" }]);
  });

  it("queues behind a working orchestrator", async () => {
    const f = fixture([term("t1", "working")], [orch(["t1"])]);
    const r = await handoff(f.deps, { task: "do x" });
    assert.equal(r.action, "queue");
    assert.equal(f.calls.send[0]!.ifStatus, "working");
  });

  it("prefers idle over done over working", async () => {
    const f = fixture([term("t1", "working"), term("t2", "done"), term("t3", "idle")], [orch(["t1", "t2", "t3"])]);
    assert.equal((await handoff(f.deps, { task: "x" })).terminal, "t3");
  });

  it("ignores terminals outside the orchestrator space, finished ones and plain shells", async () => {
    const f = fixture(
      [term("tA", "idle"), term("t1", "idle", { state: "finished" }), term("t2", null, { agent: null })],
      [orch(["t1", "t2"]), alpha],
    );
    const r = await handoff(f.deps, { task: "x" });
    assert.equal(r.action, "spawn");
    assert.equal(f.calls.send.length, 0);
  });

  it("refuses a blocked or errored orchestrator and never forces or spawns a second one", async () => {
    for (const s of ["blocked", "error"]) {
      const f = fixture([term("t1", s)], [orch(["t1"])]);
      const e = await err(handoff(f.deps, { task: "x" }));
      assert.equal(e.code, "orchestrator_not_ready");
      assert.deepEqual(e.detail.terminals, [{ terminal: "t1", status: s }]);
      assert.equal(f.calls.send.length + f.calls.run.length, 0);
    }
  });
});

describe("handoff with no live orchestrator", () => {
  it("starts one from the orchestrator template and pins it into the orchestrator space", async () => {
    const f = fixture([], [orch([])]);
    const r = await handoff(f.deps, { task: "build y", kind: "delegate", from: "t9", reply: true, name: "orch-a" });
    assert.deepEqual(f.calls.run, [{
      template: "orchestrator",
      prompt: "[work handoff] kind=delegate from=t9 reply=yes\nbuild y",
      name: "orch-a",
      cwd: "/code",
      labels: { "herdr.role": "orchestrator" },
    }]);
    assert.deepEqual(f.calls.attach, [{ address: "tORCH", spaceId: ORCH_SPACE_ID, tabName: "orch-a", allowOrchestrator: true }]);
    assert.deepEqual(r, {
      action: "spawn", terminal: "tORCH", space: ORCH_SPACE_ID, name: "orch-a", firstMessageSent: true, where: "◈ Orchestrator · o",
    });
  });

  it("falls back to home when the space has no folder and names the agent itself", async () => {
    const f = fixture([], [orch([], "")]);
    await handoff(f.deps, { task: "x" });
    assert.equal(f.calls.run[0]!.cwd, "/home/u");
    assert.match(String(f.calls.run[0]!.name), /^orchestrator-[a-z0-9]{1,5}$/);
  });

  it("reports a failed placement instead of hiding the running agent", async () => {
    const f = fixture([], [orch([])], { attachFails: true });
    const r = await handoff(f.deps, { task: "x" });
    assert.equal(r.terminal, "tORCH");
    assert.equal(r.attachError, "doc conflict");
  });
});

describe("handoff validation", () => {
  it("rejects an empty task, an unknown kind and --reply without a sender", async () => {
    const f = fixture([], [orch([])]);
    assert.equal((await err(handoff(f.deps, { task: "  " }))).code, "empty_task");
    assert.equal((await err(handoff(f.deps, { task: "x", kind: "later" as never }))).code, "bad_kind");
    assert.equal((await err(handoff(f.deps, { task: "x", reply: true }))).code, "missing_from");
  });

  it("fails when the herdr-app doc has no orchestrator space", async () => {
    const f = fixture([], [alpha]);
    assert.equal((await err(handoff(f.deps, { task: "x" }))).code, "no_orchestrator_space");
  });
});
