/**
 * `work dispatch`: hand a task to the right place. Append to an idle agent, queue behind a
 * working one, or launch a new routed agent inside a project space. Never forces a send and
 * never places agents in the orchestrator space.
 */
import { buildAgentArgv, withTemplateBody } from "./launch.js";
import { type HcPort, type RouterPort, type TermInfo } from "./ports.js";
import { resolveTargetSpace, SpaceError } from "./space.js";

export type DispatchMode = "auto" | "append" | "queue" | "new";
const MODES: readonly string[] = ["auto", "append", "queue", "new"];

export interface DispatchArgs {
  task: string;
  to?: string;
  space?: string;
  cwd?: string;
  mode?: DispatchMode;
  name?: string;
}

export interface DispatchDeps {
  router: RouterPort;
  hc: HcPort;
  currentHost: string;
  templateDir?: string;
}

export interface DispatchResult {
  action: "append" | "queue" | "new";
  terminal: string;
  space: string | null;
  [key: string]: unknown;
}

export class DispatchError extends Error {
  constructor(
    readonly code: string,
    message: string,
    readonly detail: Record<string, unknown> = {},
  ) {
    super(message);
    this.name = "DispatchError";
  }
}

const slug = (s: string) => s.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "");

/** A valid hc terminal name (`[a-z0-9_-]{1,32}`) for a dispatched agent. */
export function agentName(task: string): string {
  const suffix = Date.now().toString(36).slice(-5);
  const head = slug(task).slice(0, 32 - 3 - suffix.length - 1).replace(/-+$/, "");
  return `d-${head ? `${head}-` : ""}${suffix}`;
}

async function spaceOfTerminal(hc: HcPort, address: string): Promise<string | null> {
  for (const s of await hc.appSpaces()) {
    if (JSON.stringify(s.tabs ?? []).includes(`"terminal":${JSON.stringify(address)}`)) return s.id;
  }
  return null;
}

async function toExisting(deps: DispatchDeps, a: DispatchArgs, mode: DispatchMode): Promise<DispatchResult> {
  const to = a.to!;
  const term: TermInfo | undefined = (await deps.hc.list()).find((t) => t.address === to || t.name === to);
  if (!term) throw new DispatchError("unknown_terminal", `no terminal ${to}`);
  const notReady = (reason: string) =>
    new DispatchError("terminal_not_ready", `${term.address}: ${reason}`, { terminal: term.address, state: term.state, status: term.status });
  if (term.state !== "live") throw notReady("terminal has finished");
  const status = term.status;
  let action: "append" | "queue";
  if (status === "idle" || status === "done") action = "append";
  else if (status === "working") action = "queue";
  else throw notReady(status ? `status is ${status}; needs a person, not forcing` : "no agent status (plain program)");
  if (mode !== "auto" && mode !== action) throw notReady(`status ${status} cannot ${mode}`);
  // hc send --if only accepts idle|working; a done agent is ready for input without a guard.
  const ifStatus = status === "idle" ? "idle" : status === "working" ? "working" : undefined;
  await deps.hc.send(term.address, a.task, ifStatus ? { ifStatus } : undefined);
  return { action, terminal: term.address, space: await spaceOfTerminal(deps.hc, term.address), status };
}

async function toNew(deps: DispatchDeps, a: DispatchArgs): Promise<DispatchResult> {
  const spaces = await deps.hc.appSpaces();
  let target;
  try {
    target = resolveTargetSpace(spaces, { ...(a.space ? { space: a.space } : {}), ...(a.cwd ? { cwd: a.cwd } : {}) });
  } catch (e) {
    if (e instanceof SpaceError) throw new DispatchError(e.code, e.message, { candidates: e.candidates });
    throw e;
  }
  const route = await deps.router.route({ task: a.task, currentHost: deps.currentHost });
  const t = route.target;
  const name = a.name ?? agentName(a.task);
  const argv = buildAgentArgv(t, withTemplateBody(t.template, a.task, deps.templateDir));
  const { address, firstMessageSent } = await deps.hc.run({
    template: t.template,
    prompt: a.task,
    ...(argv ? { argv } : {}),
    name,
    cwd: target.cwd,
    labels: {
      "herdr.role": "worker",
      "herdr.provider": t.provider,
      ...(t.model ? { "herdr.model": t.model } : {}),
      ...(t.effort ? { "herdr.effort": t.effort } : {}),
    },
  });
  const out: DispatchResult = {
    action: "new",
    terminal: address,
    space: target.space.id,
    spaceName: target.space.name,
    name,
    cwd: target.cwd,
    provider: t.provider,
    ...(t.model ? { model: t.model } : {}),
    ...(t.effort ? { effort: t.effort } : {}),
    launch: argv ? "argv" : "template",
    ...(firstMessageSent !== undefined ? { firstMessageSent } : {}),
  };
  try {
    out.where = await deps.hc.attachToSpace({ address, spaceId: target.space.id, tabName: name });
  } catch (e) {
    // The agent is already running; report the placement failure instead of hiding the terminal.
    out.attachError = e instanceof Error ? e.message : String(e);
  }
  return out;
}

export async function dispatch(deps: DispatchDeps, a: DispatchArgs): Promise<DispatchResult> {
  if (!a.task.trim()) throw new DispatchError("empty_task", "--task is empty");
  const mode = a.mode ?? "auto";
  if (!MODES.includes(mode)) throw new DispatchError("bad_mode", `unknown mode ${mode}; use auto|append|queue|new`);
  if (mode === "new") return toNew(deps, a);
  if (a.to) return toExisting(deps, a, mode);
  if (mode === "auto") return toNew(deps, a);
  throw new DispatchError("missing_target", `--mode ${mode} needs --to <terminal>`);
}
