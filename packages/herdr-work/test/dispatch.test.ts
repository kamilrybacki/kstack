import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { DispatchError, dispatch } from "../src/dispatch.js";
import { ORCH_SPACE_ID, type AppSpace, type HcPort, type Route, type RouterPort, type TermInfo } from "../src/ports.js";

const term = (address: string, status: string | null, over: Partial<TermInfo> = {}): TermInfo => ({
  address, name: null, state: "live", status, turn: 1, exitCode: null, agent: "claude-code", cwd: null, parent: null, ...over,
});
const space = (id: string, name: string, folder: string, terms: string[] = []): AppSpace => ({
  id, name, folder,
  tabs: terms.map((t, i) => ({ id: `tb${i}`, name: "t", root: { id: "r", type: "row", children: [{ id: `p${i}`, type: "block", content: { terminal: t } }] } })),
});

function fixture(terms: TermInfo[] = [], spaces: AppSpace[] = []) {
  const calls = { send: [] as Array<{ address: string; text: string; ifStatus?: string }>, run: [] as Array<Record<string, unknown>>, attach: [] as Array<Record<string, unknown>> };
  const hc = {
    list: async () => terms,
    get: async (a: string) => terms.find((t) => t.address === a || t.name === a) ?? (() => { throw new Error("no such terminal"); })(),
    appSpaces: async () => spaces,
    send: async (address: string, text: string, o?: { ifStatus?: "idle" | "working" }) => { calls.send.push({ address, text, ...(o?.ifStatus ? { ifStatus: o.ifStatus } : {}) }); },
    run: async (a: Record<string, unknown>) => { calls.run.push(a); return { address: "tNEW", firstMessageSent: true }; },
    attachToSpace: async (a: Record<string, unknown>) => { calls.attach.push(a); return "Alpha · tab"; },
  } as unknown as HcPort;
  const route: Route = { target: { provider: "claude", template: "claude", model: "m1", effort: "high" } };
  const router: RouterPort = { route: async () => route };
  return { calls, deps: { hc, router, currentHost: "main-host", templateDir: "/nonexistent" } };
}
const spaces = [space(ORCH_SPACE_ID, "◈ Orchestrator", "/p"), space("spA", "Alpha", "/p/alpha", ["t1"])];

async function err(p: Promise<unknown>): Promise<DispatchError> {
  try { await p; } catch (e) { assert.ok(e instanceof DispatchError, String(e)); return e; }
  throw new assert.AssertionError({ message: "expected DispatchError" });
}

describe("dispatch --to", () => {
  it("appends to an idle terminal with --if idle", async () => {
    const f = fixture([term("t1", "idle")], spaces);
    const r = await dispatch(f.deps, { task: "do x", to: "t1" });
    assert.equal(r.action, "append");
    assert.equal(r.terminal, "t1");
    assert.equal(r.space, "spA");
    assert.deepEqual(f.calls.send, [{ address: "t1", text: "do x", ifStatus: "idle" }]);
  });

  it("appends to a done terminal without a status guard (--if only takes idle|working)", async () => {
    const f = fixture([term("t1", "done")], spaces);
    const r = await dispatch(f.deps, { task: "do x", to: "t1" });
    assert.equal(r.action, "append");
    assert.deepEqual(f.calls.send, [{ address: "t1", text: "do x" }]);
  });

  it("queues behind a working terminal with --if working", async () => {
    const f = fixture([term("t1", "working")], spaces);
    const r = await dispatch(f.deps, { task: "do x", to: "t1" });
    assert.equal(r.action, "queue");
    assert.deepEqual(f.calls.send, [{ address: "t1", text: "do x", ifStatus: "working" }]);
  });

  it("fails on blocked or error terminals and never forces", async () => {
    for (const s of ["blocked", "error"]) {
      const f = fixture([term("t1", s)], spaces);
      const e = await err(dispatch(f.deps, { task: "x", to: "t1" }));
      assert.equal(e.code, "terminal_not_ready");
      assert.equal(f.calls.send.length, 0);
    }
  });

  it("fails on finished terminals and on status-less plain programs", async () => {
    assert.equal((await err(dispatch(fixture([term("t1", "idle", { state: "finished" })]).deps, { task: "x", to: "t1" }))).code, "terminal_not_ready");
    assert.equal((await err(dispatch(fixture([term("t1", null)]).deps, { task: "x", to: "t1" }))).code, "terminal_not_ready");
  });

  it("reports an unknown terminal as an error", async () => {
    assert.equal((await err(dispatch(fixture([]).deps, { task: "x", to: "t9" }))).code, "unknown_terminal");
  });

  it("explicit append/queue modes must match the terminal status", async () => {
    assert.equal((await err(dispatch(fixture([term("t1", "working")]).deps, { task: "x", to: "t1", mode: "append" }))).code, "terminal_not_ready");
    assert.equal((await err(dispatch(fixture([term("t1", "idle")]).deps, { task: "x", to: "t1", mode: "queue" }))).code, "terminal_not_ready");
    assert.equal((await err(dispatch(fixture([]).deps, { task: "x", mode: "append" }))).code, "missing_target");
  });
});

describe("dispatch new", () => {
  it("routes, launches in the space folder and attaches it to the space", async () => {
    const f = fixture([], spaces);
    const r = await dispatch(f.deps, { task: "build it", space: "spA", name: "w-1" });
    assert.equal(r.action, "new");
    assert.equal(r.terminal, "tNEW");
    assert.equal(r.space, "spA");
    assert.equal(r.provider, "claude");
    assert.equal(f.calls.run.length, 1);
    assert.equal(f.calls.run[0]!.cwd, "/p/alpha");
    assert.equal(f.calls.run[0]!.name, "w-1");
    assert.ok(Array.isArray(f.calls.run[0]!.argv), "routed model/effort go through argv");
    assert.equal((f.calls.run[0]!.labels as Record<string, string>)["herdr.role"], "worker");
    assert.equal(f.calls.attach.length, 1);
    assert.equal(f.calls.attach[0]!.spaceId, "spA");
    assert.equal(f.calls.attach[0]!.address, "tNEW");
  });

  it("is the default without --to, and --cwd maps through the space matcher", async () => {
    const f = fixture([], spaces);
    const r = await dispatch(f.deps, { task: "t", cwd: "/p/alpha-wt/feat" });
    assert.equal(r.action, "new");
    assert.equal(r.space, "spA");
    assert.equal(f.calls.run[0]!.cwd, "/p/alpha-wt/feat");
  });

  it("refuses to place into the orchestrator space and lists candidates when nothing matches", async () => {
    const f = fixture([], spaces);
    assert.equal((await err(dispatch(f.deps, { task: "t", space: ORCH_SPACE_ID }))).code, "orchestrator_space");
    const e = await err(dispatch(f.deps, { task: "t", cwd: "/nowhere" }));
    assert.equal(e.code, "no_space");
    assert.deepEqual((e.detail.candidates as Array<{ id: string }>).map((c) => c.id), ["spA"]);
    assert.equal(f.calls.run.length, 0);
  });

  it("rejects an empty task and an unknown mode", async () => {
    assert.equal((await err(dispatch(fixture([], spaces).deps, { task: " ", space: "spA" }))).code, "empty_task");
    assert.equal((await err(dispatch(fixture([], spaces).deps, { task: "t", space: "spA", mode: "bogus" as never }))).code, "bad_mode");
  });

  it("mode new with --to ignores the terminal and still needs a space", async () => {
    const f = fixture([term("t1", "idle")], spaces);
    assert.equal((await err(dispatch(f.deps, { task: "t", to: "t1", mode: "new" }))).code, "missing_target");
  });
});
