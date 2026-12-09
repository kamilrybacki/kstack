import { basename } from "node:path";
import type {
  BeadsPort,
  HcPort,
  Issue,
  OrchestratorConfig,
  Route,
  RouterPort,
  Target,
  TermInfo,
} from "./ports.js";

export const ORCH_LABEL = "orch";

export interface TaskMeta {
  cwd: string;
  review?: boolean;
}

const META_RE = /^<!-- orch (\{.*?\}) -->\n?/;

export function encodeDescription(text: string, meta: TaskMeta): string {
  return `<!-- orch ${JSON.stringify(meta)} -->\n${text}`;
}

export function decodeDescription(description: string | null | undefined): {
  text: string;
  meta: TaskMeta | null;
} {
  const d = description ?? "";
  const m = META_RE.exec(d);
  if (!m) return { text: d, meta: null };
  try {
    return { text: d.slice(m[0].length), meta: JSON.parse(m[1]!) as TaskMeta };
  } catch {
    return { text: d.slice(m[0].length), meta: null };
  }
}

export function terminalName(taskId: string, attempt: number): string {
  const safe = taskId.toLowerCase().replace(/[^a-z0-9_-]/g, "-");
  const suffix = `-a${attempt}`;
  return `w-${safe}`.slice(0, 32 - suffix.length) + suffix;
}

function attemptOf(name: string | null, taskId: string): number | null {
  if (!name) return null;
  const base = terminalName(taskId, 0).slice(0, -3); // strip "-a0"
  const m = new RegExp(`^${base.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}-a(\\d+)$`).exec(name);
  return m ? Number(m[1]) : null;
}

function parseRoute(notes: string | null | undefined): Route | null {
  const lines = (notes ?? "").split("\n").filter((l) => l.includes("[orch] route "));
  const last = lines.at(-1);
  if (!last) return null;
  const json = last.slice(last.indexOf("[orch] route ") + "[orch] route ".length);
  try {
    return JSON.parse(json) as Route;
  } catch {
    return null;
  }
}

export interface TickReport {
  dispatched: string[];
  completed: string[];
  retried: string[];
  failed: string[];
  released: string[];
  skipped: string[];
}

export function emptyReport(): TickReport {
  return { dispatched: [], completed: [], retried: [], failed: [], released: [], skipped: [] };
}

type Verdict = "running" | "done" | "failed" | "blocked";

function verdict(t: TermInfo): Verdict {
  if (t.state === "finished") return t.exitCode === 0 ? "done" : "failed";
  if (t.status === "error") return "failed";
  if (t.status === "blocked") return "blocked";
  if (t.status === "done" && t.turn >= 1) return "done";
  return "running";
}

export class Orchestrator {
  constructor(
    private readonly beads: BeadsPort,
    private readonly router: RouterPort,
    private readonly hc: HcPort,
    private readonly cfg: OrchestratorConfig,
  ) {}

  /** The single entry point: a plain-language request becomes a queued Beads task. */
  async submit(
    text: string,
    opts: { cwd: string; priority?: number; review?: boolean },
  ): Promise<string> {
    const clean = text.trim();
    if (!clean) throw new Error("Empty task");
    const title = clean.length > 80 ? `${clean.slice(0, 77)}...` : clean;
    const proj = basename(opts.cwd).toLowerCase().replace(/[^a-z0-9._-]/g, "-");
    return this.beads.create({
      title,
      description: encodeDescription(clean, { cwd: opts.cwd, review: opts.review }),
      priority: opts.priority ?? 2,
      labels: proj ? [ORCH_LABEL, `project:${proj}`] : [ORCH_LABEL],
    });
  }

  /** One reconciliation pass. Safe to run repeatedly and after a restart: all state lives in Beads + hc. */
  async tick(): Promise<TickReport> {
    const report = emptyReport();
    const terminals = await this.hc.list();

    const active = await this.beads.list({ labels: [ORCH_LABEL], status: "in_progress" });
    for (const issue of active) {
      await this.monitor(issue, terminals, report);
    }

    const stillActive =
      active.length - report.completed.length - report.failed.length - report.released.length;
    const free = this.cfg.maxParallel - stillActive;
    if (free > 0) {
      const ready = await this.beads.ready({ labels: [ORCH_LABEL], limit: free });
      for (const candidate of ready) {
        await this.dispatchNew(candidate, report);
      }
    }
    return report;
  }

  private async monitor(issue: Issue, terminals: TermInfo[], report: TickReport): Promise<void> {
    const mine = terminals
      .map((t) => ({ t, attempt: attemptOf(t.name, issue.id) }))
      .filter((x): x is { t: TermInfo; attempt: number } => x.attempt !== null)
      .sort((a, b) => a.attempt - b.attempt);
    const latest = mine.at(-1);

    if (!latest) {
      // Claimed but never launched (daemon died in between): hand it back to the queue.
      await this.beads.note(issue.id, "[orch] released: claimed but no terminal was started");
      await this.beads.update(issue.id, { status: "open" });
      report.released.push(issue.id);
      return;
    }

    const v = verdict(latest.t);
    if (v === "running") return;

    if (v === "blocked") {
      const full = await this.beads.show(issue.id);
      const marker = `[orch] blocked attempt=${latest.attempt}`;
      if (!(full.notes ?? "").includes(marker)) {
        await this.beads.note(
          issue.id,
          `${marker} terminal=${latest.t.address}: the agent needs a person (hc attach ${latest.t.address})`,
        );
      }
      return;
    }

    const full = await this.beads.show(issue.id);
    const { text, meta } = decodeDescription(full.description);

    if (v === "done") {
      const out = (await this.hc.tail(latest.t.address, 15).catch(() => "")).trim();
      if (out) await this.beads.note(issue.id, `[orch] result (terminal ${latest.t.address}):\n${out.slice(-1500)}`);
      await this.beads.close(issue.id, `done by ${latest.t.name} (attempt ${latest.attempt})`);
      report.completed.push(issue.id);
      if (meta?.review) await this.queueReview(issue, text, meta);
      return;
    }

    // failed
    const route = parseRoute(full.notes);
    const plan = [route?.target, route?.fallback, route?.escalate].filter(Boolean) as Target[];
    const next = latest.attempt < this.cfg.maxAttempts ? plan[latest.attempt] : undefined;
    if (!next || !meta) {
      await this.beads.note(issue.id, `[orch] failed after ${latest.attempt} attempt(s); needs a person (terminal ${latest.t.address})`);
      await this.beads.update(issue.id, { status: "blocked" });
      report.failed.push(issue.id);
      return;
    }
    await this.beads.note(
      issue.id,
      `[orch] attempt ${latest.attempt} failed (terminal ${latest.t.address}); retrying on ${next.provider}`,
    );
    await this.launch(issue.id, text, meta, next, latest.attempt + 1);
    report.retried.push(issue.id);
  }

  private async dispatchNew(candidate: Issue, report: TickReport): Promise<void> {
    try {
      await this.beads.claim(candidate.id);
    } catch {
      report.skipped.push(candidate.id); // someone else got it
      return;
    }
    const full = await this.beads.show(candidate.id);
    const { text, meta } = decodeDescription(full.description);
    if (!meta) {
      await this.beads.note(candidate.id, "[orch] not an orchestrator task (no meta header); releasing");
      await this.beads.update(candidate.id, { status: "open" });
      report.skipped.push(candidate.id);
      return;
    }

    const route = await this.router.route({ task: text, currentHost: this.cfg.currentHost });
    await this.beads.note(candidate.id, `[orch] route ${JSON.stringify(route)}`);
    if (route.remote) {
      await this.beads.note(
        candidate.id,
        `[orch] use-jev prefers host ${route.host}, no remote machine is registered in hc: running on ${this.cfg.currentHost}`,
      );
    }
    await this.launch(candidate.id, text, meta, route.target, 1);
    report.dispatched.push(candidate.id);
  }

  private async launch(
    id: string,
    text: string,
    meta: TaskMeta,
    target: Target,
    attempt: number,
  ): Promise<void> {
    const name = terminalName(id, attempt);
    const prompt =
      `${text}\n\n---\nOrchestrator task ${id} (attempt ${attempt}). Work in ${meta.cwd}. ` +
      `When finished, end your last message with a short summary of what changed and what you verified.`;
    const proj = basename(meta.cwd).toLowerCase().replace(/[^a-z0-9._-]/g, "-");
    const { address } = await this.hc.run({
      template: target.template,
      prompt,
      name,
      cwd: meta.cwd,
      labels: {
        "herdr.task": id,
        "herdr.orch": "1",
        "herdr.provider": target.provider,
        ...(proj ? { "herdr.project": proj } : {}),
      },
      parent: this.cfg.parentTerminal,
    });
    await this.beads.note(
      id,
      `[orch] dispatched attempt=${attempt} provider=${target.provider} template=${target.template}` +
        `${target.model ? ` model=${target.model}` : ""} terminal=${address} name=${name}`,
    );
  }

  private async queueReview(issue: Issue, text: string, meta: TaskMeta): Promise<void> {
    await this.beads.create({
      title: `Review: ${issue.title}`.slice(0, 80),
      description: encodeDescription(
        `Review the changes made for task ${issue.id} in ${meta.cwd}. Original request:\n\n${text}\n\n` +
          `Read-only: do not edit files; list concrete problems or say it is fine.`,
        { cwd: meta.cwd },
      ),
      priority: 2,
      labels: [ORCH_LABEL],
    });
  }
}
