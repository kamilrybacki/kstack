import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { ORCH_SPACE_ID, type AppSpace, type TermInfo } from "../src/ports.js";
import { buildSnapshot } from "../src/snapshot.js";

const term = (address: string, over: Partial<TermInfo> = {}): TermInfo => ({
  address, name: null, state: "live", status: null, turn: 0, exitCode: null, agent: null, cwd: null, parent: null, ...over,
});
const space = (id: string, name: string, folder: string, terms: string[]): AppSpace => ({
  id, name, folder,
  tabs: terms.map((t, i) => ({
    id: `tb${id}${i}`, name: `tab${i}`,
    root: { id: `r${i}`, type: "row", children: [{ id: `p${i}`, type: "block", content: { terminal: t } }] },
  })),
});

describe("buildSnapshot", () => {
  it("groups terminals by space and lists unplaced ones", () => {
    const snap = buildSnapshot(
      [space("spA", "Alpha", "/p/alpha", ["t1"]), space(ORCH_SPACE_ID, "◈ Orchestrator", "/p", ["t2"])],
      [term("t1", { agent: "claude-code", status: "working", turn: 3, cwd: "/p/alpha", name: "w" }), term("t2"), term("t3", { parent: "t1" })],
    );
    assert.equal(snap.spaces.length, 2);
    const a = snap.spaces[0]!;
    assert.deepEqual(a.tabs, ["tab0"]);
    assert.deepEqual(a.terminals, [{ address: "t1", name: "w", agent: "claude-code", status: "working", turn: 3, cwd: "/p/alpha", parent: null }]);
    assert.equal(a.orchestrator, false);
    assert.equal(snap.spaces[1]!.orchestrator, true);
    assert.deepEqual(snap.unplaced.map((t) => t.address), ["t3"]);
    assert.equal(snap.unplaced[0]!.parent, "t1");
  });

  it("skips finished terminals and tolerates unknown ones in the doc", () => {
    const snap = buildSnapshot([space("spA", "Alpha", "/p/alpha", ["t1", "tGone"])], [term("t1", { state: "finished" })]);
    assert.deepEqual(snap.spaces[0]!.terminals, []);
    assert.deepEqual(snap.unplaced, []);
  });
});
