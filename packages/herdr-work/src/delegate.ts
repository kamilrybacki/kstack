/**
 * `work delegate`: start one subtask worker with the model and effort use-jev routes for it.
 * Supervisors call this instead of a hand-built `hc run`, which always ran the template default.
 */
import { buildAgentArgv, withTemplateBody } from "./launch.js";
import type { HcPort, RouterPort } from "./ports.js";

export interface DelegateResult {
  address: string;
  name: string;
  provider: string;
  template: string;
  model?: string;
  effort?: string;
  variant?: string;
  launch: "argv" | "template";
  firstMessageSent?: boolean;
}

/** A valid hc terminal name (`[a-z0-9_-]{1,32}`) for a subtask of `parentTask`. */
export function workerName(parentTask: string, text: string): string {
  const slug = (s: string) => s.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "");
  const head = `s-${slug(parentTask)}`.slice(0, 20);
  const words = slug(text).slice(0, 31 - head.length);
  return (words ? `${head}-${words}` : head).replace(/-+$/, "").slice(0, 32);
}

export async function delegate(
  deps: { router: RouterPort; hc: HcPort; currentHost: string; templateDir?: string },
  a: { text: string; parentTask: string; cwd: string; name?: string; parentTerminal?: string },
): Promise<DelegateResult> {
  if (!a.text.trim()) throw new Error("delegate: empty subtask text");
  if (!a.parentTask.trim()) throw new Error("delegate: --parent <TASK_ID> is required");
  const route = await deps.router.route({ task: a.text, currentHost: deps.currentHost });
  const t = route.target;
  const name = a.name ?? workerName(a.parentTask, a.text);
  const argv = buildAgentArgv(t, withTemplateBody(t.template, a.text, deps.templateDir));
  const { address, firstMessageSent } = await deps.hc.run({
    template: t.template,
    prompt: a.text,
    ...(argv ? { argv } : {}),
    name,
    cwd: a.cwd,
    labels: {
      "herdr.role": "worker",
      "herdr.parent-task": a.parentTask,
      "herdr.provider": t.provider,
      ...(t.model ? { "herdr.model": t.model } : {}),
      ...(t.effort ? { "herdr.effort": t.effort } : {}),
    },
    ...(a.parentTerminal ? { parent: a.parentTerminal } : {}),
    // Workers die with their supervisor, so `hc wait --children` covers them.
    outliveParent: false,
  });
  return {
    address,
    name,
    provider: t.provider,
    template: t.template,
    ...(t.model ? { model: t.model } : {}),
    ...(t.effort ? { effort: t.effort } : {}),
    ...(t.variant ? { variant: t.variant } : {}),
    launch: argv ? "argv" : "template",
    ...(firstMessageSent !== undefined ? { firstMessageSent } : {}),
  };
}
