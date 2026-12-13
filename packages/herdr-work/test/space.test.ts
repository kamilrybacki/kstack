import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { ORCH_SPACE_ID } from "../src/ports.js";
import { matchSpace, resolveTargetSpace, SpaceError } from "../src/space.js";

const sp = (id: string, name: string, folder: string) => ({ id, name, folder });
const spaces = [
  sp(ORCH_SPACE_ID, "◈ Orchestrator", "/mnt/nas/code"),
  sp("spAAA", "Alpha", "/mnt/nas/code/alpha"),
  sp("spBBB", "Beta", "/mnt/nas/code/beta"),
  sp("spNAS", "NAS", "/mnt/nas/code"),
  sp("spNone", "Scratch", ""),
];

describe("matchSpace", () => {
  it("prefers an exact folder match", () => {
    assert.equal(matchSpace(spaces, "/mnt/nas/code/alpha")?.space.id, "spAAA");
    assert.equal(matchSpace(spaces, "/mnt/nas/code/alpha/")?.kind, "exact");
  });

  it("maps a subdirectory to the longest parent folder", () => {
    const m = matchSpace(spaces, "/mnt/nas/code/alpha/src/deep");
    assert.equal(m?.space.id, "spAAA");
    assert.equal(m?.kind, "parent");
  });

  it("does not match a sibling that merely shares a name prefix", () => {
    assert.equal(matchSpace(spaces, "/mnt/nas/code/alphabet")?.space.id, "spNAS");
  });

  it("maps a sibling worktree dir <folder>-wt/... to <folder>", () => {
    const m = matchSpace(spaces, "/mnt/nas/code/alpha-wt/feat-x");
    assert.equal(m?.space.id, "spAAA");
    assert.equal(m?.kind, "worktree");
    assert.equal(matchSpace(spaces, "/mnt/nas/code/alpha-wt")?.space.id, "spAAA");
  });

  it("never returns the orchestrator space, even for its own folder", () => {
    const only = [spaces[0]!];
    assert.equal(matchSpace(only, "/mnt/nas/code"), null);
    assert.equal(matchSpace(spaces, "/mnt/nas/code")?.space.id, "spNAS");
  });

  it("ignores spaces without a folder and returns null when nothing matches", () => {
    assert.equal(matchSpace(spaces, "/elsewhere/project"), null);
    assert.equal(matchSpace([spaces[4]!], "/anything"), null);
  });
});

describe("resolveTargetSpace", () => {
  it("resolves --space by id or exact name, defaulting cwd to the folder", () => {
    assert.deepEqual(resolveTargetSpace(spaces, { space: "spBBB" }), { space: spaces[2], cwd: "/mnt/nas/code/beta" });
    assert.equal(resolveTargetSpace(spaces, { space: "beta" }).space.id, "spBBB");
  });

  it("keeps an explicit --cwd with --space", () => {
    assert.equal(resolveTargetSpace(spaces, { space: "spAAA", cwd: "/mnt/nas/code/alpha/sub" }).cwd, "/mnt/nas/code/alpha/sub");
  });

  it("resolves --cwd through the matcher", () => {
    assert.equal(resolveTargetSpace(spaces, { cwd: "/mnt/nas/code/beta-wt/x" }).space.id, "spBBB");
  });

  it("refuses the orchestrator space", () => {
    assert.throws(() => resolveTargetSpace(spaces, { space: ORCH_SPACE_ID }), (e: unknown) => e instanceof SpaceError && e.code === "orchestrator_space");
  });

  it("fails with candidates instead of falling back", () => {
    assert.throws(
      () => resolveTargetSpace(spaces, { cwd: "/elsewhere" }),
      (e: unknown) => e instanceof SpaceError && e.code === "no_space" && e.candidates.length === 4 && !e.candidates.some((c) => c.id === ORCH_SPACE_ID),
    );
    assert.throws(() => resolveTargetSpace(spaces, { space: "nope" }), (e: unknown) => e instanceof SpaceError && e.code === "unknown_space");
    assert.throws(() => resolveTargetSpace(spaces, {}), (e: unknown) => e instanceof SpaceError && e.code === "missing_target");
  });
});
