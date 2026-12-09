import assert from "node:assert/strict";
import { describe, it } from "node:test";
import {
  decodeDescription,
  encodeDescription,
  Orchestrator,
  terminalName,
} from "../src/orchestrator.js";
import type {
  BeadsPort,
  HcPort,
  Issue,
  Route,
  RouterPort,
  TermInfo,
} from "../src/ports.js";

class FakeBeads implements BeadsPort {
  issues = new Map<string, Issue>();
  claimedBy = new Set<string>();
  failClaimFor = new Set<string>();
  private n = 0;

  async create(a: { title: string; description: string; priority?: number; labels: string[] }) {
    const id = `task-${++this.n}`;
    this.issues.set(id, { id, title: a.title, status: "open", description: a.description, notes: "", labels: a.labels });
    return id;
  }
  async ready(a: { labels: string[]; limit: number }) {
    return [...this.issues.values()]
      .filter((i) => i.status === "open" && a.labels.every((l) => i.labels?.includes(l)))
      .slice(0, a.limit);
  }
  async list(a: { labels: string[]; status: string }) {
    return [...this.issues.values()].filter(
      (i) => i.status === a.status && a.labels.every((l) => i.labels?.includes(l)),
    );
  }
  async show(id: string) {
    return structuredClone(this.issues.get(id)!);
  }
  async claim(id: string) {
    if (this.failClaimFor.has(id)) throw new Error("already claimed");
    this.issues.get(id)!.status = "in_progress";
  }
  async update(id: string, patch: { status?: string }) {
    if (patch.status) this.issues.get(id)!.status = patch.status;
  }
  async note(id: string, text: string) {
    const i = this.issues.get(id)!;
    i.notes = `${i.notes ?? ""}${text}\n`;
  }
  async close(id: string) {
    this.issues.get(id)!.status = "closed";
  }
}

const ROUTE: Route = {
  role: "implement",
  target: { provider: "opencode", template: "opencode" },
  fallback: { provider: "codex", template: "codex" },
  escalate: { provider: "claude", template: "claude" },
};

class FakeRouter implements RouterPort {
  calls = 0;
  constructor(private readonly fixed: Route = ROUTE) {}
  async route(): Promise<Route> {
    this.calls++;
    return this.fixed;
  }
}

class FakeHc implements HcPort {
  terms = new Map<string, TermInfo>();
  runs: Array<{ template: string; name: string; cwd: string; parent?: string; prompt: string; labels: Record<string, string> }> = [];
  output = "all green";
  private n = 0;

  async list() {
    return [...this.terms.values()];
  }
  async get(address: string) {
    return [...this.terms.values()].find((t) => t.address === address)!;
  }
  async run(a: { template: string; prompt: string; name: string; cwd: string; labels: Record<string, string>; parent?: string }) {
    const address = `t${100 + ++this.n}`;
    this.runs.push(a);
    this.terms.set(a.name, { address, name: a.name, state: "live", status: null, turn: 0, exitCode: null });
    return { address };
  }
  async tail() {
    return this.output;
  }
  set(name: string, patch: Partial<TermInfo>) {
    Object.assign(this.terms.get(name)!, patch);
  }
}

function setup(over: { maxParallel?: number; maxAttempts?: number; parentTerminal?: string } = {}) {
  const beads = new FakeBeads();
  const hc = new FakeHc();
  const router = new FakeRouter();
  const orch = new Orchestrator(beads, router, hc, {
    maxParallel: over.maxParallel ?? 3,
    maxAttempts: over.maxAttempts ?? 3,
    currentHost: "main-host",
    parentTerminal: over.parentTerminal,
  });
  return { beads, hc, router, orch };
}

describe("herdr-work orchestrator", () => {
  it("description meta round-trips and terminal names are valid hc names", () => {
    const d = encodeDescription("do the thing", { cwd: "/x/y", review: true });
    assert.deepEqual(decodeDescription(d), { text: "do the thing", meta: { cwd: "/x/y", review: true } });
    assert.equal(decodeDescription("plain").meta, null);
    const name = terminalName("TASK-1XZ", 2);
    assert.match(name, /^[a-z0-9_-]{1,32}$/);
    assert.ok(terminalName("x".repeat(80), 12).length <= 32);
  });

  it("submit queues a Beads task; tick routes it and launches exactly one terminal in the right cwd", async () => {
    const { orch, beads, hc, router } = setup({ parentTerminal: "orch" });
    const id = await orch.submit("Add tests for lru.ts", { cwd: "/work/repo" });
    const r1 = await orch.tick();
    assert.deepEqual(r1.dispatched, [id]);
    assert.equal(hc.runs.length, 1);
    assert.equal(hc.runs[0]!.template, "opencode");
    assert.equal(hc.runs[0]!.cwd, "/work/repo");
    assert.equal(hc.runs[0]!.parent, "orch");
    assert.equal(hc.runs[0]!.labels["herdr.task"], id);
    assert.match(hc.runs[0]!.prompt, /Add tests for lru\.ts/);
    assert.equal(beads.issues.get(id)!.status, "in_progress");
    assert.match(beads.issues.get(id)!.notes!, /\[orch\] route /);

    // a second tick while the agent is still working must not launch anything again
    const r2 = await orch.tick();
    assert.equal(hc.runs.length, 1);
    assert.equal(router.calls, 1);
    assert.deepEqual(r2.dispatched, []);
  });

  it("completes the task once the agent reports done after at least one turn, and records the result", async () => {
    const { orch, beads, hc } = setup();
    const id = await orch.submit("Fix bug", { cwd: "/r" });
    await orch.tick();
    const name = hc.runs[0]!.name;

    hc.set(name, { status: "done", turn: 0 }); // not a real finish: no turn yet
    assert.deepEqual((await orch.tick()).completed, []);

    hc.set(name, { status: "done", turn: 1 });
    const r = await orch.tick();
    assert.deepEqual(r.completed, [id]);
    assert.equal(beads.issues.get(id)!.status, "closed");
    assert.match(beads.issues.get(id)!.notes!, /\[orch\] result[\s\S]*all green/);
  });

  it("fails over fallback -> escalate on failed attempts, then parks the task as blocked", async () => {
    const { orch, beads, hc } = setup({ maxAttempts: 3 });
    const id = await orch.submit("Hard task", { cwd: "/r" });
    await orch.tick();
    hc.set(hc.runs[0]!.name, { state: "finished", exitCode: 1 });

    const r2 = await orch.tick();
    assert.deepEqual(r2.retried, [id]);
    assert.equal(hc.runs[1]!.template, "codex");
    assert.equal(hc.runs[1]!.name, terminalName(id, 2));

    hc.set(hc.runs[1]!.name, { status: "error" });
    const r3 = await orch.tick();
    assert.deepEqual(r3.retried, [id]);
    assert.equal(hc.runs[2]!.template, "claude");

    hc.set(hc.runs[2]!.name, { state: "finished", exitCode: 2 });
    const r4 = await orch.tick();
    assert.deepEqual(r4.failed, [id]);
    assert.equal(beads.issues.get(id)!.status, "blocked");
    assert.equal(hc.runs.length, 3);
  });

  it("notes a blocked agent once and keeps the task in progress", async () => {
    const { orch, beads, hc } = setup();
    const id = await orch.submit("Needs approval", { cwd: "/r" });
    await orch.tick();
    hc.set(hc.runs[0]!.name, { status: "blocked" });
    await orch.tick();
    await orch.tick();
    const notes = beads.issues.get(id)!.notes!;
    assert.equal(notes.match(/\[orch\] blocked attempt=1/g)!.length, 1);
    assert.equal(beads.issues.get(id)!.status, "in_progress");
  });

  it("respects maxParallel and picks up queued work as slots free", async () => {
    const { orch, hc } = setup({ maxParallel: 2 });
    const a = await orch.submit("a", { cwd: "/r" });
    await orch.submit("b", { cwd: "/r" });
    await orch.submit("c", { cwd: "/r" });
    await orch.tick();
    assert.equal(hc.runs.length, 2);
    await orch.tick();
    assert.equal(hc.runs.length, 2);

    hc.set(hc.runs[0]!.name, { state: "finished", exitCode: 0 });
    const r = await orch.tick();
    assert.deepEqual(r.completed, [a]);
    assert.equal(hc.runs.length, 3);
  });

  it("skips a task another orchestrator claimed first", async () => {
    const { orch, beads, hc } = setup();
    const id = await orch.submit("race", { cwd: "/r" });
    beads.failClaimFor.add(id);
    const r = await orch.tick();
    assert.deepEqual(r.skipped, [id]);
    assert.equal(hc.runs.length, 0);
  });

  it("releases a task that was claimed but never launched (daemon died in between)", async () => {
    const { orch, beads, hc } = setup();
    const id = await orch.submit("orphan", { cwd: "/r" });
    await beads.claim(id); // claimed, no terminal exists
    const r = await orch.tick();
    // released in this tick, then picked up again by the dispatch step of the same tick
    assert.deepEqual(r.released, [id]);
    assert.deepEqual(r.dispatched, [id]);
    assert.equal(hc.runs.length, 1);
  });

  it("queues a review task when the original asked for one", async () => {
    const { orch, beads, hc } = setup();
    const id = await orch.submit("Implement X", { cwd: "/r", review: true });
    await orch.tick();
    hc.set(hc.runs[0]!.name, { state: "finished", exitCode: 0 });
    await orch.tick();
    const review = [...beads.issues.values()].find((i) => i.title.startsWith("Review:"));
    assert.ok(review);
    assert.notEqual(review!.id, id);
    assert.match(review!.description!, /Read-only/);
    assert.equal(decodeDescription(review!.description).meta?.review, undefined);
  });

  it("ignores Beads tasks that carry no orchestrator meta header", async () => {
    const { orch, beads, hc } = setup();
    beads.issues.set("task-x", { id: "task-x", title: "manual", status: "open", description: "no meta", notes: "", labels: ["orch"] });
    const r = await orch.tick();
    assert.deepEqual(r.skipped, ["task-x"]);
    assert.equal(hc.runs.length, 0);
    assert.equal(beads.issues.get("task-x")!.status, "open");
  });
});
