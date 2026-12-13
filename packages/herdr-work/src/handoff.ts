/**
 * `work handoff`: give a task to the herdr orchestrator agent in the ◈ Orchestrator space,
 * which then routes it with `work dispatch`. Reuses a live orchestrator (append when idle or
 * done, queue when working); starts one from the `orchestrator` template when none is live.
 * Never forces a send: a blocked or errored orchestrator is refused.
 */
import { ORCH_SPACE_ID, type AppSpace, type HcPort, type TermInfo } from "./ports.js";

export type HandoffKind = "start" | "delegate";
const KINDS: readonly string[] = ["start", "delegate"];

export interface HandoffArgs {
  task: string;
  /** start: new top-level work; delegate: a piece of the caller's work. */
  kind?: HandoffKind;
  /** Calling terminal (default $HC_TERMINAL_ID); recorded so the orchestrator knows the source. */
  from?: string;
  /** Ask the orchestrator to send the placement back to `from`. */
  reply?: boolean;
  /** Name for a newly started orchestrator. */
  name?: string;
}

export interface HandoffDeps {
  hc: HcPort;
  /** Fallback cwd when the orchestrator space has no folder. */
  home: string;
}

export interface HandoffResult {
  action: "append" | "queue" | "spawn";
  terminal: string;
  space: string;
  [key: string]: unknown;
}

export class HandoffError extends Error {
  constructor(
    readonly code: string,
    message: string,
    readonly detail: Record<string, unknown> = {},
  ) {
    super(message);
    this.name = "HandoffError";
  }
}

/** Terminal addresses pinned into a space's tabs. */
export function terminalsOf(space: AppSpace): string[] {
  return (space.tabs ?? []).flatMap((tab) => (tab.root?.children ?? []).map((c) => c.content?.terminal).filter((t): t is string => !!t));
}

/** The message the orchestrator receives: a header it can parse, then the task verbatim. */
export function handoffMessage(a: HandoffArgs): string {
  const kind = a.kind ?? "start";
  const header = [`[work handoff] kind=${kind}`];
  if (a.from) header.push(`from=${a.from}`);
  if (a.from && a.reply) header.push("reply=yes");
  return `${header.join(" ")}\n${a.task.trim()}`;
}

const READY_ORDER: Record<string, number> = { idle: 0, done: 1, working: 2 };

/** Best live orchestrator agent: idle, then done, then working. Null if none is usable. */
function pick(terms: TermInfo[]): { ready: TermInfo | null; stuck: TermInfo[] } {
  const live = terms.filter((t) => t.state === "live" && t.agent);
  const ready = live
    .filter((t) => t.status !== null && t.status in READY_ORDER)
    .sort((x, y) => READY_ORDER[x.status!]! - READY_ORDER[y.status!]!)[0];
  return { ready: ready ?? null, stuck: live.filter((t) => t.status === "blocked" || t.status === "error") };
}

const orchName = () => `orchestrator-${Date.now().toString(36).slice(-5)}`;

export async function handoff(deps: HandoffDeps, a: HandoffArgs): Promise<HandoffResult> {
  if (!a.task.trim()) throw new HandoffError("empty_task", "--task is empty");
  if (a.kind && !KINDS.includes(a.kind)) throw new HandoffError("bad_kind", `unknown kind ${a.kind}; use start|delegate`);
  if (a.reply && !a.from) throw new HandoffError("missing_from", "--reply needs --from <terminal> or $HC_TERMINAL_ID");

  const orch = (await deps.hc.appSpaces()).find((s) => s.id === ORCH_SPACE_ID);
  if (!orch) throw new HandoffError("no_orchestrator_space", `herdr-app has no orchestrator space ${ORCH_SPACE_ID}`);

  const pinned = new Set(terminalsOf(orch));
  const terms = (await deps.hc.list()).filter((t) => pinned.has(t.address));
  const message = handoffMessage(a);
  const { ready, stuck } = pick(terms);

  if (ready) {
    const action = ready.status === "working" ? "queue" : "append";
    // hc send --if only accepts idle|working; a done agent is ready for input without a guard.
    const ifStatus = ready.status === "idle" ? "idle" : ready.status === "working" ? "working" : undefined;
    await deps.hc.send(ready.address, message, ifStatus ? { ifStatus } : undefined);
    return { action, terminal: ready.address, space: orch.id, status: ready.status };
  }
  if (stuck.length > 0) {
    throw new HandoffError("orchestrator_not_ready", "the orchestrator needs a person; not forcing", {
      terminals: stuck.map((t) => ({ terminal: t.address, status: t.status })),
    });
  }

  const name = a.name ?? orchName();
  const { address, firstMessageSent } = await deps.hc.run({
    template: "orchestrator",
    prompt: message,
    name,
    cwd: orch.folder || deps.home,
    labels: { "herdr.role": "orchestrator" },
  });
  const out: HandoffResult = {
    action: "spawn",
    terminal: address,
    space: orch.id,
    name,
    ...(firstMessageSent !== undefined ? { firstMessageSent } : {}),
  };
  try {
    out.where = await deps.hc.attachToSpace({ address, spaceId: orch.id, tabName: name, allowOrchestrator: true });
  } catch (e) {
    // The orchestrator is already running; report the placement failure instead of hiding it.
    out.attachError = e instanceof Error ? e.message : String(e);
  }
  return out;
}
