import assert from "node:assert/strict";
import { mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { describe, it } from "node:test";
import {
  decodeDescription,
  encodeDescription,
  formatTabTitle,
  Orchestrator,
  terminalName,
} from "../src/orchestrator.js";
import type {
  BeadsPort,
  HandoffPort,
  HcPort,
  Issue,
  QuotaPort,
  Route,
  RouterPort,
  TermInfo,
} from "../src/ports.js";
import {
  detectInteractiveMenu,
  detectQuotaExhaustion,
  formatLimitsText,
  formatResetIn,
  getExhaustedProviders,
  isPromptReady,
  readQuotaSnapshot,
} from "../src/quota.js";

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
  async list(a: { labels: string[]; status?: string }) {
    return [...this.issues.values()].filter(
      (i) => (!a.status || i.status === a.status) && a.labels.every((l) => i.labels?.includes(l)),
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
  next?: Route;
  constructor(private readonly fixed: Route = ROUTE) {}
  async route(): Promise<Route> {
    this.calls++;
    return this.next ?? this.fixed;
  }
}

class FakeHc implements HcPort {
  terms = new Map<string, TermInfo>();
  runs: Array<{ template: string; name: string; cwd: string; parent?: string; prompt: string; labels: Record<string, string>; argv?: string[] }> = [];
  sent: Array<{ address: string; text: string }> = [];
  attached: Array<{ address: string; cwd: string; tabName: string }> = [];
  killed: string[] = [];
  outputByAddr = new Map<string, string>();
  nextFirstMessageSent: boolean | undefined = true;
  output = "all green";
  private n = 0;

  async list() {
    return [...this.terms.values()];
  }
  async get(address: string) {
    return [...this.terms.values()].find((t) => t.address === address)!;
  }
  async run(a: { template: string; prompt: string; name: string; cwd: string; labels: Record<string, string>; parent?: string; argv?: string[]; outliveParent?: boolean }) {
    const address = `t${100 + ++this.n}`;
    this.runs.push(a);
    this.terms.set(a.name, { address, name: a.name, state: "live", status: null, turn: 0, exitCode: null });
    const firstMessageSent = this.nextFirstMessageSent;
    this.nextFirstMessageSent = true;
    return { address, firstMessageSent };
  }
  async send(address: string, text: string) {
    this.sent.push({ address, text });
  }
  async attachToSpace(a: { address: string; cwd: string; tabName: string }) {
    this.attached.push(a);
    return `Project / 2`;
  }
  async tail(address: string) {
    return this.outputByAddr.get(address) ?? this.output;
  }
  async kill(address: string) {
    this.killed.push(address);
    for (const t of this.terms.values()) {
      if (t.address === address) {
        t.state = "finished";
        t.exitCode = 143;
      }
    }
  }
  set(name: string, patch: Partial<TermInfo>) {
    Object.assign(this.terms.get(name)!, patch);
  }
}

class FakeHandoff implements HandoffPort {
  inits: Array<{ threadId: string; cwd: string; provider: string }> = [];
  context = "<herdr_handoff_context>Prior supervisor progress</herdr_handoff_context>";
  async initThread(a: { threadId: string; cwd: string; provider: string }) {
    this.inits.push(a);
  }
  async getPromptContext() {
    return this.context;
  }
}

function setup(
  over: {
    maxParallel?: number;
    maxAttempts?: number;
    parentTerminal?: string;
    promptReadyWaitMs?: number;
    quota?: QuotaPort;
  } = {},
) {
  const beads = new FakeBeads();
  const hc = new FakeHc();
  const router = new FakeRouter();
  const handoff = new FakeHandoff();
  const orch = new Orchestrator(
    beads,
    router,
    hc,
    {
      maxParallel: over.maxParallel ?? 3,
      maxAttempts: over.maxAttempts ?? 3,
      currentHost: "main-host",
      parentTerminal: over.parentTerminal,
      promptReadyWaitMs: over.promptReadyWaitMs ?? 0,
      templateDir: "/nonexistent-templates",
    },
    handoff,
    over.quota,
  );
  return { beads, hc, router, handoff, orch };
}

describe("herdr-work orchestrator", () => {
  it("launches the supervisor with the routed model and effort as a raw argv", async () => {
    const { orch, beads, hc, router } = setup();
    router.next = {
      ...ROUTE,
      target: { provider: "codex", template: "codex", model: "gpt-6.1-terra", effort: "high" },
    };
    const id = await orch.submit("Refactor parser", { cwd: "/work/repo" });
    await orch.tick();
    const run = hc.runs[0]!;
    assert.ok(run.argv, "expected a raw argv");
    assert.deepEqual(run.argv.slice(run.argv.indexOf("-m"), run.argv.indexOf("-m") + 4), [
      "-m",
      "gpt-6.1-terra",
      "-c",
      'model_reasoning_effort="high"',
    ]);
    assert.match(run.argv.at(-1)!, /Refactor parser/);
    assert.equal(run.labels["herdr.model"], "gpt-6.1-terra");
    assert.equal(run.labels["herdr.effort"], "high");
    assert.match(beads.issues.get(id)!.notes!, /model=gpt-6\.1-terra effort=high launch=argv/);
  });

  it("uses the plain template when the route has no model or effort", async () => {
    const { orch, hc } = setup();
    await orch.submit("Add tests", { cwd: "/work/repo" });
    await orch.tick();
    assert.equal(hc.runs[0]!.argv, undefined);
  });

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
    // Top-level interactive supervisor terminal stays alive for the user!
    assert.equal(hc.killed.length, 0);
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

  it("detects quota exhaustion on a live supervisor, kills it, and swaps to another harness with Beads checkpoints + herdr-handoff", async () => {
    assert.equal(detectQuotaExhaustion("You've hit your weekly limit · resets 2pm"), "claude_weekly_limit");
    assert.equal(detectQuotaExhaustion("Error: insufficient_quota"), "openai_quota");
    assert.equal(detectQuotaExhaustion("All tests passed"), null);

    const { orch, beads, hc, handoff } = setup({ maxAttempts: 3, parentTerminal: "orch" });
    const epicId = await orch.submit("Build OAuth2 login flow", { cwd: "/work/app" });
    await orch.tick();

    // Verify initial supervisor got atomic Beads subtask instructions & herdr-handoff init
    assert.equal(hc.runs.length, 1);
    assert.equal(hc.runs[0]!.labels["herdr.role"], "supervisor");
    assert.match(hc.runs[0]!.prompt, new RegExp(`parent:${epicId}`));
    assert.equal(handoff.inits.length, 1);

    // Simulate supervisor creating 2 atomic subtasks: 1 closed checkpoint, 1 still open
    beads.issues.set("sub-1", {
      id: "sub-1",
      title: "Add OAuth config schema",
      status: "closed",
      labels: [`parent:${epicId}`, "subtask"],
    });
    beads.issues.set("sub-2", {
      id: "sub-2",
      title: "Implement callback handler",
      status: "open",
      labels: [`parent:${epicId}`, "subtask"],
    });

    // Supervisor #1 (opencode) hits quota while still live
    const term1 = hc.terms.get(hc.runs[0]!.name)!;
    hc.outputByAddr.set(term1.address, "Error: You've hit your weekly limit · resets 2pm");

    const swapReport = await orch.tick();
    assert.deepEqual(swapReport.swappedOnQuota, [epicId]);
    assert.deepEqual(swapReport.retried, [epicId]);
    assert.deepEqual(hc.killed, [term1.address]);

    // Replacement supervisor launched on a DIFFERENT harness (codex) with Beads checkpoints + handoff
    assert.equal(hc.runs.length, 2);
    assert.equal(hc.runs[1]!.template, "codex");
    assert.match(hc.runs[1]!.prompt, /PRZEJĘCIE NADZORU/);
    assert.match(hc.runs[1]!.prompt, /✓ sub-1: Add OAuth config schema/);
    assert.match(hc.runs[1]!.prompt, /○ sub-2: Implement callback handler/);
    assert.match(hc.runs[1]!.prompt, /Prior supervisor progress/);
  });

  it("pins terminal to project space, detects startup menu, and delivers dropped first prompt once menu clears", async () => {
    assert.equal(
      detectInteractiveMenu("Make auto mode your default permission mode?\n ❯ 1. Yes"),
      "claude_permission_mode_menu",
    );

    const { orch, beads, hc } = setup();
    hc.nextFirstMessageSent = false; // simulate first_message dropped during startup menu
    const id = await orch.submit("Audit API routes", { cwd: "/mnt/nas/code/ddu" });
    await orch.tick();

    assert.equal(hc.attached.length, 1);
    assert.equal(hc.attached[0]!.cwd, "/mnt/nas/code/ddu");
    assert.equal(hc.attached[0]!.tabName, "Audit API routes · opencode");
    assert.equal(
      formatTabTitle("kontynuujmy nasze planowanie architektury dla całego systemu", "codex"),
      "Kontynuujmy nasze planowanie… · codex",
    );
    const addr = hc.terms.get(hc.runs[0]!.name)!.address;

    // Tick while startup menu is still on screen -> flagged as blocked_menu, prompt NOT sent yet
    hc.outputByAddr.set(addr, "Make auto mode your default permission mode?\n ❯ 1. Yes");
    await orch.tick();
    assert.match(beads.issues.get(id)!.notes!, /\[orch\] blocked_menu attempt=1 kind=claude_permission_mode_menu/);
    assert.equal(hc.sent.length, 0);

    // User clicks through menu -> next tick automatically injects the saved structured prompt!
    hc.outputByAddr.set(addr, "Claude Code ready >");
    await orch.tick();
    assert.equal(hc.sent.length, 1);
    assert.equal(hc.sent[0]!.address, addr);
    assert.match(hc.sent[0]!.text, /Audit API routes/);
    assert.match(beads.issues.get(id)!.notes!, /\[orch\] prompt_sent attempt=1/);
  });

  it("cancel kills live terminals, closes open subtasks, and closes parent task", async () => {
    const { orch, beads, hc } = setup();
    const id = await orch.submit("Cancelable task", { cwd: "/work/app" });
    await orch.tick();
    const addr = hc.terms.get(hc.runs[0]!.name)!.address;

    beads.issues.set("sub-open", {
      id: "sub-open",
      title: "Remaining subtask",
      status: "open",
      labels: [`parent:${id}`, "subtask"],
    });

    const res = await orch.cancel(id);
    assert.deepEqual(res.killedTerminals, [addr]);
    assert.deepEqual(res.closedSubtasks, ["sub-open"]);
    assert.equal(beads.issues.get(id)!.status, "closed");
    assert.equal(beads.issues.get("sub-open")!.status, "closed");
    assert.deepEqual(hc.killed, [addr]);
  });

  it("preflight quota check skips exhausted providers BEFORE spawning a terminal", async () => {
    const dir = mkdtempSync(join(tmpdir(), "herdr-work-quota-"));
    const cachePath = join(dir, "quotas.json");
    writeFileSync(
      cachePath,
      JSON.stringify({
        providers: [
          {
            provider: "claude",
            windows: [
              { id: "five_hour", kind: "session", percentUsed: 0, percentRemaining: 100 },
              {
                id: "seven_day",
                kind: "weekly",
                percentUsed: 100,
                percentRemaining: 0,
                resetsAt: "2099-01-01T00:00:00Z",
              },
            ],
          },
        ],
      }),
    );

    const exhausted = getExhaustedProviders({ cachePath, nowMs: Date.parse("2026-12-09T12:00:00Z") });
    assert.equal(exhausted.has("claude"), true);
    assert.match(exhausted.get("claude")!, /weekly 100% used/);

    const snap = readQuotaSnapshot(cachePath, { includeLocalHarnesses: false });
    assert.equal(snap?.providers.length, 1);
    const formatted = formatLimitsText(snap, Date.parse("2026-12-09T12:00:00Z"));
    assert.match(formatted, /0% wolne/);
    assert.match(formatted, /100% wolne/);
    assert.equal(formatResetIn("2026-12-09T13:15:00Z", Date.parse("2026-12-09T12:00:00Z")), "za 1h 15m");

    const { orch, beads, hc, router } = setup({
      quota: { exhausted: () => exhausted },
    });
    router.next = {
      sensitivity: "restricted",
      target: { provider: "claude", template: "claude" },
      fallback: { provider: "codex", template: "codex" },
    };

    const id = await orch.submit("Check architecture", { cwd: "/work/ddu" });
    const r = await orch.tick();
    assert.deepEqual(r.dispatched, [id]);
    assert.equal(hc.runs.length, 1);
    assert.equal(hc.runs[0]!.template, "codex");
    assert.match(beads.issues.get(id)!.notes!, /\[orch\] preflight skipped claude .* selected codex/);
  });

  it("preflight waits without spawning when all eligible providers are exhausted", async () => {
    const exhausted = new Map([
      ["claude", "weekly 100% used"],
      ["codex", "session 100% used"],
    ]);
    const { orch, beads, hc, router } = setup({
      quota: { exhausted: () => exhausted },
    });
    router.next = {
      sensitivity: "restricted",
      target: { provider: "claude", template: "claude" },
      fallback: { provider: "codex", template: "codex" },
    };

    const id = await orch.submit("Restricted audit", { cwd: "/work/ddu" });
    const r = await orch.tick();
    assert.deepEqual(r.dispatched, []);
    assert.equal(hc.runs.length, 0);
    assert.match(beads.issues.get(id)!.notes!, /\[orch\] preflight_waiting:/);
  });

  it("detects Claude interactive limit dialog and delivers prompt immediately after boot when ready", async () => {
    assert.equal(
      detectQuotaExhaustion(
        "What do you want to do?\n ❯ 1. Stop and wait for limit to reset\n   2. Switch to usage credits",
      ),
      "claude_limit_dialog",
    );
    assert.equal(isPromptReady("Welcome back Kamil!\n❯\n  bypass permissions on"), true);
    assert.equal(
      isPromptReady("What do you want to do?\n ❯ 1. Stop and wait for limit to reset"),
      false,
    );

    const { orch, beads, hc } = setup({ promptReadyWaitMs: 50 });
    hc.nextFirstMessageSent = false;
    hc.outputByAddr.set("t101", "Welcome back Kamil!\n❯\n");

    const id = await orch.submit("Immediate prompt test", { cwd: "/work/app" });
    await orch.tick();

    // Prompt was delivered immediately inside launchSupervisor without waiting for a second tick!
    assert.equal(hc.sent.length, 1);
    assert.match(hc.sent[0]!.text, /Immediate prompt test/);
    assert.match(beads.issues.get(id)!.notes!, /immediate post-boot delivery/);
  });

  it("honors preferredProvider ahead of router default, while still respecting preflight quota", async () => {
    const { orch, hc } = setup();
    const id1 = await orch.submit("Use Claude please", {
      cwd: "/work/app",
      preferredProvider: "claude",
    });
    await orch.tick();
    assert.equal(hc.runs.length, 1);
    assert.equal(hc.runs[0]!.template, "claude");
    assert.equal(hc.runs[0]!.labels["herdr.task"], id1);

    // If preferredProvider is exhausted in preflight, gracefully fall back to router target
    const { orch: orch2, hc: hc2 } = setup({
      quota: { exhausted: () => new Map([["claude", "weekly 100% used"]]) },
    });
    await orch2.submit("Fallback when preferred is exhausted", {
      cwd: "/work/app",
      preferredProvider: "claude",
    });
    await orch2.tick();
    assert.equal(hc2.runs.length, 1);
    assert.equal(hc2.runs[0]!.template, "opencode");
  });
});
