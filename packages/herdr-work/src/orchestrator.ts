import { existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";
import { basename, dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import type {
  BeadsPort,
  HandoffPort,
  HcPort,
  Issue,
  OrchestratorConfig,
  QuotaPort,
  Route,
  RouterPort,
  Target,
  TermInfo,
} from "./ports.js";
import { buildAgentArgv, withTemplateBody } from "./launch.js";
import { detectInteractiveMenu, detectQuotaExhaustion, isPromptReady } from "./quota.js";

const REPO_ROOT = join(dirname(fileURLToPath(import.meta.url)), "..", "..");
const TEMPLATES_DIR = join(REPO_ROOT, "templates");

function renderTemplate(fileName: string, vars: Record<string, string>): string {
  const fullPath = join(TEMPLATES_DIR, fileName);
  let tpl = readFileSync(fullPath, "utf8");
  for (const [k, v] of Object.entries(vars)) {
    tpl = tpl.replaceAll(`{{${k}}}`, v);
  }
  return tpl.trim();
}

function promptCachePath(taskId: string, attempt: number): string {
  const base =
    process.env.WORK_STATE_DIR ??
    join(homedir(), ".local", "state", "herdr-work");
  return join(base, "prompts", `${taskId}-a${attempt}.md`);
}

function savePendingPrompt(taskId: string, attempt: number, text: string): void {
  const p = promptCachePath(taskId, attempt);
  mkdirSync(dirname(p), { recursive: true });
  writeFileSync(p, text, "utf8");
}

function loadPendingPrompt(taskId: string, attempt: number): string | null {
  const p = promptCachePath(taskId, attempt);
  return existsSync(p) ? readFileSync(p, "utf8") : null;
}

export const SUPPORTED_PROVIDERS = ["claude", "codex", "opencode", "pi"] as const;
export type SupportedProvider = (typeof SUPPORTED_PROVIDERS)[number];

export function normalizeProvider(raw: string | null | undefined): SupportedProvider | undefined {
  const clean = (raw ?? "").trim().toLowerCase();
  if (!clean || clean === "auto" || clean === "none" || clean === "default") return undefined;
  if ((SUPPORTED_PROVIDERS as readonly string[]).includes(clean)) {
    return clean as SupportedProvider;
  }
  return undefined;
}

function prefsFilePath(): string {
  const base = process.env.WORK_STATE_DIR ?? join(homedir(), ".local", "state", "herdr-work");
  return join(base, "prefs.json");
}

export function loadPreferredProvider(): SupportedProvider | undefined {
  const p = prefsFilePath();
  if (!existsSync(p)) return undefined;
  try {
    const j = JSON.parse(readFileSync(p, "utf8")) as { preferredProvider?: string };
    return normalizeProvider(j.preferredProvider);
  } catch {
    return undefined;
  }
}

export function savePreferredProvider(provider: SupportedProvider | undefined): void {
  const p = prefsFilePath();
  mkdirSync(dirname(p), { recursive: true });
  writeFileSync(p, JSON.stringify({ preferredProvider: provider ?? null }, null, 2), "utf8");
}

export const ORCH_LABEL = "orch";

export interface TaskMeta {
  cwd: string;
  review?: boolean;
  preferredProvider?: string;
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

/** Human-readable tab/agent title for Ovis & hc (derived from the user's task prompt). */
export function formatTabTitle(text: string, provider: string, maxLen = 34): string {
  const firstLine =
    text
      .split(/\r?\n/)
      .map((l) => l.trim())
      .find(Boolean) ?? "";
  const cleaned = firstLine
    .replace(/^@[a-z0-9._-]+\s+/i, "")
    .replace(/^[-*#>\s]+/, "")
    .replace(/\s+/g, " ")
    .trim();

  if (!cleaned) return `Task · ${provider}`;

  const cap = cleaned.charAt(0).toUpperCase() + cleaned.slice(1);
  let short = cap;
  if (cap.length > maxLen) {
    const cut = cap.slice(0, maxLen - 1);
    const lastSpace = cut.lastIndexOf(" ");
    short = `${(lastSpace > maxLen * 0.5 ? cut.slice(0, lastSpace) : cut).trimEnd()}…`;
  }
  return `${short} · ${provider}`;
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

function parseUsedProviders(notes: string | null | undefined): Set<string> {
  const used = new Set<string>();
  for (const line of (notes ?? "").split("\n")) {
    const m = /\[orch\] dispatched attempt=\d+(?: role=\S+)? provider=([a-z0-9._-]+)/.exec(line);
    if (m?.[1]) used.add(m[1]);
  }
  return used;
}

function pickNextTarget(
  route: Route | null,
  attempt: number,
  maxAttempts: number,
  usedProviders: Set<string>,
  preferDistinctProvider: boolean,
  exhaustedProviders?: Map<string, string>,
): Target | undefined {
  if (attempt >= maxAttempts) return undefined;
  const plan = buildCandidatePlan(route);
  const isAvailable = (t: Target) => !exhaustedProviders?.has(t.provider.toLowerCase());

  if (preferDistinctProvider) {
    const distinct = plan.find((t) => !usedProviders.has(t.provider) && isAvailable(t));
    if (distinct) return distinct;
  }
  const byIndex = plan[attempt];
  if (byIndex && isAvailable(byIndex)) return byIndex;
  return plan.find((t) => !usedProviders.has(t.provider) && isAvailable(t)) ?? plan.find(isAvailable);
}

function buildCandidatePlan(route: Route | null, preferredProvider?: string): Target[] {
  const isRestricted = route?.sensitivity === "restricted";
  const pref = normalizeProvider(preferredProvider);
  const prefTarget: Target | undefined = pref ? { provider: pref, template: pref } : undefined;
  const backups: Target[] = isRestricted
    ? [
        { provider: "codex", template: "codex" },
        { provider: "claude", template: "claude" },
      ]
    : [
        { provider: "codex", template: "codex" },
        { provider: "opencode", template: "opencode" },
        { provider: "pi", template: "pi" },
        { provider: "claude", template: "claude" },
      ];
  const raw = [prefTarget, route?.target, route?.fallback, route?.escalate, ...backups].filter(
    Boolean,
  ) as Target[];
  const seen = new Set<string>();
  const out: Target[] = [];
  for (const t of raw) {
    const key = t.provider.toLowerCase();
    if (seen.has(key)) continue;
    seen.add(key);
    out.push(t);
  }
  return out;
}

function chooseAvailableTarget(
  route: Route,
  exhausted: Map<string, string>,
  preferredProvider?: string,
): { target: Target | null; skipped: Array<{ provider: string; reason: string }> } {
  const skipped: Array<{ provider: string; reason: string }> = [];
  for (const cand of buildCandidatePlan(route, preferredProvider)) {
    const key = cand.provider.toLowerCase();
    const reason = exhausted.get(key);
    if (reason) {
      skipped.push({ provider: cand.provider, reason });
      continue;
    }
    return { target: cand, skipped };
  }
  return { target: null, skipped };
}

function sleep(ms: number): Promise<void> {
  return new Promise((r) => setTimeout(r, ms));
}

export interface TickReport {
  dispatched: string[];
  completed: string[];
  retried: string[];
  swappedOnQuota: string[];
  failed: string[];
  released: string[];
  skipped: string[];
}

export function emptyReport(): TickReport {
  return {
    dispatched: [],
    completed: [],
    retried: [],
    swappedOnQuota: [],
    failed: [],
    released: [],
    skipped: [],
  };
}

type Verdict = "running" | "done" | "failed" | "blocked";

function verdict(t: TermInfo): Verdict {
  if (t.state === "finished") return t.exitCode === 0 ? "done" : "failed";
  if (t.status === "error") return "failed";
  if (t.status === "blocked") return "blocked";
  if (t.status === "done" && t.turn >= 1) return "done";
  return "running";
}

function formatBeadsCheckpoints(parentId: string, subtasks: Issue[]): string {
  if (subtasks.length === 0) {
    return `Brak jeszcze utworzonych subtasków w Beads dla parent:${parentId}. Sprawdź git status/diff i utwórz atomowe subtaski przed dalszą pracą.`;
  }
  const closed = subtasks.filter((s) => s.status === "closed");
  const inProg = subtasks.filter((s) => s.status === "in_progress");
  const open = subtasks.filter((s) => s.status === "open" || s.status === "blocked");

  const lines: string[] = [
    `Stan checkpointów w Beads (parent:${parentId} — ${closed.length}/${subtasks.length} zamkniętych):`,
  ];
  if (closed.length > 0) {
    lines.push("  [DONE — NIE powtarzaj]:");
    for (const s of closed) lines.push(`    ✓ ${s.id}: ${s.title}`);
  }
  if (inProg.length > 0) {
    lines.push("  [IN_PROGRESS — zweryfikuj stan w repo i dokończ]:");
    for (const s of inProg) lines.push(`    ● ${s.id}: ${s.title}`);
  }
  if (open.length > 0) {
    lines.push("  [OPEN — kolejne do delegowania]:");
    for (const s of open) lines.push(`    ○ ${s.id}: ${s.title}`);
  }
  return lines.join("\n");
}

export class Orchestrator {
  constructor(
    private readonly beads: BeadsPort,
    private readonly router: RouterPort,
    private readonly hc: HcPort,
    private readonly cfg: OrchestratorConfig,
    private readonly handoff?: HandoffPort,
    private readonly quota?: QuotaPort,
  ) {}

  private async getExhausted(): Promise<Map<string, string>> {
    if (!this.quota) return new Map();
    try {
      return await this.quota.exhausted();
    } catch {
      return new Map();
    }
  }

  /** The single entry point: a plain-language request becomes a queued Beads epic/task. */
  async submit(
    text: string,
    opts: { cwd: string; priority?: number; review?: boolean; preferredProvider?: string },
  ): Promise<string> {
    const clean = text.trim();
    if (!clean) throw new Error("Empty task");
    const title = clean.length > 80 ? `${clean.slice(0, 77)}...` : clean;
    const proj = basename(opts.cwd).toLowerCase().replace(/[^a-z0-9._-]/g, "-");
    const pref = normalizeProvider(opts.preferredProvider);
    return this.beads.create({
      title,
      description: encodeDescription(clean, {
        cwd: opts.cwd,
        review: opts.review,
        ...(pref ? { preferredProvider: pref } : {}),
      }),
      priority: opts.priority ?? 2,
      labels: proj ? [ORCH_LABEL, `project:${proj}`] : [ORCH_LABEL],
    });
  }

  /**
   * Stop and cancel a task cleanly:
   * - kills & removes all hc terminals belonging to this task (and removes their tabs in Ovis)
   * - closes any open/in_progress Beads subtasks (`parent:<taskId>`)
   * - closes the parent Beads task as cancelled so the daemon stops monitoring/retrying it
   */
  async cancel(taskId: string, reason = "cancelled by user"): Promise<{
    killedTerminals: string[];
    closedSubtasks: string[];
  }> {
    const terminals = await this.hc.list().catch(() => [] as TermInfo[]);
    const mine = terminals.filter((t) => attemptOf(t.name, taskId) !== null);
    const killedTerminals: string[] = [];

    for (const t of mine) {
      if (t.state === "live") {
        await this.hc.kill(t.address).catch(() => {});
        killedTerminals.push(t.address);
      }
      if (this.hc.detachFromSpace) {
        await this.hc.detachFromSpace(t.address).catch(() => {});
      }
      if (this.hc.rm) {
        await this.hc.rm(t.address).catch(() => {});
      }
    }

    const subtasks = await this.beads
      .list({ labels: [`parent:${taskId}`] })
      .catch(() => [] as Issue[]);
    const closedSubtasks: string[] = [];
    for (const sub of subtasks) {
      if (sub.status !== "closed") {
        await this.beads.close(sub.id, reason).catch(() => {});
        closedSubtasks.push(sub.id);
      }
    }

    await this.beads.note(
      taskId,
      `[orch] cancelled: ${reason} (killed=${killedTerminals.join(",") || "none"}, closed_subtasks=${closedSubtasks.length})`,
    ).catch(() => {});
    await this.beads.close(taskId, reason);

    return { killedTerminals, closedSubtasks };
  }

  /**
   * One reconciliation pass.
   * The deterministic daemon does NOT decompose or execute work itself:
   * - picks a supervisor model based on current limits (`use_jev__route_task`)
   * - launches the supervisor agent (which breaks the task into atomic Beads subtasks and delegates them)
   * - monitors ONLY whether the supervisor finished, failed, or hit a quota/rate limit
   * - on quota exhaustion or crash, swaps to another available supervisor harness with Beads checkpoints + herdr-handoff context
   */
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
      // Claimed but no supervisor terminal exists yet (e.g., daemon died or router failed after claim).
      // Recover directly in place instead of bouncing status back to "open" (avoids beads-mcp reopen bug).
      const full = await this.beads.show(issue.id);
      const { text, meta } = decodeDescription(full.description);
      if (!meta) {
        await this.beads.note(issue.id, "[orch] in_progress without meta header; marking blocked");
        await this.beads.update(issue.id, { status: "blocked" }).catch(() => {});
        report.failed.push(issue.id);
        return;
      }
      const route = await this.router.route({ task: text, currentHost: this.cfg.currentHost });
      const exhausted = await this.getExhausted();
      const { target, skipped } = chooseAvailableTarget(route, exhausted, meta.preferredProvider);
      if (!target) {
        const summary = skipped.map((s) => `${s.provider}: ${s.reason}`).join("; ");
        const marker = `[orch] preflight_waiting:`;
        if (!(full.notes ?? "").includes(marker)) {
          await this.beads.note(
            issue.id,
            `${marker} all eligible providers exhausted (${summary}); will auto-start when quota resets`,
          );
        }
        return;
      }
      await this.beads.note(issue.id, `[orch] route ${JSON.stringify(route)}`);
      if (skipped.length > 0) {
        const summary = skipped.map((s) => `${s.provider} (${s.reason})`).join(", ");
        await this.beads.note(
          issue.id,
          `[orch] preflight skipped ${summary}; selected ${target.provider}`,
        );
      }
      await this.launchSupervisor(issue.id, text, meta, target, 1, null);
      report.released.push(issue.id);
      report.dispatched.push(issue.id);
      return;
    }

    // Always inspect recent terminal output to catch quota exhaustion OR startup menus!
    const tail = (await this.hc.tail(latest.t.address, 25).catch(() => "")).trim();
    const quotaHit = detectQuotaExhaustion(tail);
    if (quotaHit) {
      await this.swapSupervisor(issue, latest, `quota_exhausted:${quotaHit}`, true, report);
      return;
    }

    if (latest.t.state === "live") {
      const menuKind = detectInteractiveMenu(tail);
      if (menuKind) {
        const full = await this.beads.show(issue.id);
        const marker = `[orch] blocked_menu attempt=${latest.attempt} kind=${menuKind}`;
        if (!(full.notes ?? "").includes(marker)) {
          await this.beads.note(
            issue.id,
            `${marker} terminal=${latest.t.address}: agent czeka na wybór w menu startowym (otwórz ${latest.t.name} w Ovis lub hc attach ${latest.t.address})`,
          );
        }
        return;
      }

      // If first_message was dropped during boot/menu and menu is now gone, deliver the saved structured prompt!
      const fullCheck = await this.beads.show(issue.id);
      const notes = fullCheck.notes ?? "";
      const pendingMarker = `[orch] prompt_pending attempt=${latest.attempt}`;
      const sentMarker = `[orch] prompt_sent attempt=${latest.attempt}`;
      if (notes.includes(pendingMarker) && !notes.includes(sentMarker)) {
        const saved = loadPendingPrompt(issue.id, latest.attempt);
        if (saved) {
          await this.hc.send(latest.t.address, saved);
          await this.beads.note(
            issue.id,
            `${sentMarker} terminal=${latest.t.address} (delayed delivery after boot/menu)`,
          );
          return;
        }
      }
    }

    const v = verdict(latest.t);
    if (v === "running") return;

    if (v === "blocked") {
      const full = await this.beads.show(issue.id);
      const marker = `[orch] blocked attempt=${latest.attempt}`;
      if (!(full.notes ?? "").includes(marker)) {
        await this.beads.note(
          issue.id,
          `${marker} terminal=${latest.t.address}: supervisor needs a person (hc attach ${latest.t.address})`,
        );
      }
      return;
    }

    const full = await this.beads.show(issue.id);
    const { text, meta } = decodeDescription(full.description);

    if (v === "done") {
      if (tail) {
        await this.beads.note(
          issue.id,
          `[orch] result (supervisor ${latest.t.address}):\n${tail.slice(-1500)}`,
        );
      }
      await this.beads.close(issue.id, `done by supervisor ${latest.t.name} (attempt ${latest.attempt})`);
      // Only auto-close subtask workers; NEVER kill top-level interactive supervisor terminals the user may still be using!
      const isSubtask = (full.labels ?? issue.labels ?? []).some(
        (l) => l === "subtask" || l.startsWith("parent:"),
      );
      if (isSubtask) {
        for (const { t } of mine) {
          if (t.state === "live") {
            await this.hc.kill(t.address).catch(() => {});
          }
          if (this.hc.detachFromSpace) {
            await this.hc.detachFromSpace(t.address).catch(() => {});
          }
          if (this.hc.rm) {
            await this.hc.rm(t.address).catch(() => {});
          }
        }
      }
      report.completed.push(issue.id);
      if (meta?.review) await this.queueReview(issue, text, meta);
      return;
    }

    // Failed (non-zero exit or error status) -> swap supervisor to next model/harness
    await this.swapSupervisor(issue, latest, `supervisor_failed`, false, report);
  }

  private async swapSupervisor(
    issue: Issue,
    latest: { t: TermInfo; attempt: number },
    reason: string,
    isQuota: boolean,
    report: TickReport,
  ): Promise<void> {
    if (latest.t.state === "live") {
      await this.hc.kill(latest.t.address).catch(() => {});
    }
    if (this.hc.detachFromSpace) {
      await this.hc.detachFromSpace(latest.t.address).catch(() => {});
    }
    if (this.hc.rm) {
      await this.hc.rm(latest.t.address).catch(() => {});
    }

    const full = await this.beads.show(issue.id);
    const { text, meta } = decodeDescription(full.description);
    const route = parseRoute(full.notes);
    const usedProviders = parseUsedProviders(full.notes);
    const exhausted = await this.getExhausted();
    const next = pickNextTarget(
      route,
      latest.attempt,
      this.cfg.maxAttempts,
      usedProviders,
      isQuota,
      exhausted,
    );

    if (!next || !meta) {
      await this.beads.note(
        issue.id,
        `[orch] supervisor stopped (${reason}) after ${latest.attempt} attempt(s); no fallback model left (terminal ${latest.t.address})`,
      );
      await this.beads.update(issue.id, { status: "blocked" });
      report.failed.push(issue.id);
      return;
    }

    await this.beads.note(
      issue.id,
      `[orch] supervisor_swap reason=${reason} attempt=${latest.attempt}->${latest.attempt + 1} next_provider=${next.provider} old_terminal=${latest.t.address}`,
    );

    await this.launchSupervisor(issue.id, text, meta, next, latest.attempt + 1, reason);
    report.retried.push(issue.id);
    if (isQuota) report.swappedOnQuota.push(issue.id);
  }

  private async dispatchNew(candidate: Issue, report: TickReport): Promise<void> {
    try {
      await this.beads.claim(candidate.id);
    } catch {
      report.skipped.push(candidate.id);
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
    const exhausted = await this.getExhausted();
    const { target, skipped } = chooseAvailableTarget(route, exhausted, meta.preferredProvider);
    await this.beads.note(
      candidate.id,
      `[orch] route ${JSON.stringify(route)}${meta.preferredProvider ? ` preferred=${meta.preferredProvider}` : ""}`,
    );
    if (!target) {
      const summary = skipped.map((s) => `${s.provider}: ${s.reason}`).join("; ");
      await this.beads.note(
        candidate.id,
        `[orch] preflight_waiting: all eligible providers exhausted (${summary}); will auto-start when quota resets`,
      );
      report.skipped.push(candidate.id);
      return;
    }
    if (skipped.length > 0) {
      const summary = skipped.map((s) => `${s.provider} (${s.reason})`).join(", ");
      await this.beads.note(
        candidate.id,
        `[orch] preflight skipped ${summary}; selected ${target.provider}`,
      );
    }
    if (route.remote) {
      await this.beads.note(
        candidate.id,
        `[orch] use-jev prefers host ${route.host}, no remote machine registered in hc: running supervisor on ${this.cfg.currentHost}`,
      );
    }
    await this.launchSupervisor(candidate.id, text, meta, target, 1, null);
    report.dispatched.push(candidate.id);
  }

  private async launchSupervisor(
    id: string,
    text: string,
    meta: TaskMeta,
    target: Target,
    attempt: number,
    takeoverReason: string | null,
  ): Promise<void> {
    const name = terminalName(id, attempt);
    const proj = basename(meta.cwd).toLowerCase().replace(/[^a-z0-9._-]/g, "-");

    // 1. Ensure logical herdr-handoff thread exists (threadId = taskId)
    if (this.handoff) {
      await this.handoff
        .initThread({
          threadId: id,
          cwd: meta.cwd,
          provider: target.provider,
          parentTerminal: this.cfg.parentTerminal,
        })
        .catch(() => {});
    }

    // 2. Render structured supervisor prompt from Markdown template
    let prompt: string;
    if (attempt === 1) {
      prompt = renderTemplate("supervisor-initial.md", {
        TASK_ID: id,
        PROJECT_NAME: proj || basename(meta.cwd),
        CWD: meta.cwd,
        PROVIDER: target.provider,
        ATTEMPT: String(attempt),
        USER_REQUEST: text,
      });
    } else {
      const subtasks = await this.beads
        .list({ labels: [`parent:${id}`] })
        .catch(() => [] as Issue[]);
      const checkpointSummary = formatBeadsCheckpoints(id, subtasks);
      const handoffCtx = this.handoff
        ? await this.handoff
            .getPromptContext({
              threadId: id,
              cwd: meta.cwd,
              provider: target.provider,
            })
            .catch(() => null)
        : null;

      prompt = renderTemplate("supervisor-takeover.md", {
        TASK_ID: id,
        PROJECT_NAME: proj || basename(meta.cwd),
        CWD: meta.cwd,
        PROVIDER: target.provider,
        ATTEMPT: String(attempt),
        TAKEOVER_REASON: takeoverReason ?? "failover",
        USER_REQUEST: text,
        CHECKPOINTS: checkpointSummary,
        HANDOFF_SECTION: handoffCtx
          ? `## Kontekst przekazany przez herdr-handoff\n${handoffCtx}`
          : "",
      });
    }

    savePendingPrompt(id, attempt, prompt);

    // hc templates drop extra args: a routed model/effort needs a raw argv.
    const argv = buildAgentArgv(target, withTemplateBody(target.template, prompt, this.cfg.templateDir));
    const { address, firstMessageSent } = await this.hc.run({
      template: target.template,
      prompt,
      ...(argv ? { argv } : {}),
      name,
      cwd: meta.cwd,
      labels: {
        "herdr.task": id,
        "herdr.orch": "1",
        "herdr.role": "supervisor",
        "herdr.provider": target.provider,
        ...(target.model ? { "herdr.model": target.model } : {}),
        ...(target.effort ? { "herdr.effort": target.effort } : {}),
        ...(proj ? { "herdr.project": proj } : {}),
      },
      parent: this.cfg.parentTerminal,
    });

    // Pin terminal into its matching project space (e.g. DDU) or ◈ Orchestrator in Ovis/Herdr!
    const tabName = formatTabTitle(text, target.provider);
    const where = this.hc.attachToSpace
      ? await this.hc
          .attachToSpace({
            address,
            cwd: meta.cwd,
            tabName,
          })
          .catch(() => null)
      : null;

    await this.beads.note(
      id,
      `[orch] dispatched attempt=${attempt} role=supervisor provider=${target.provider} template=${target.template}` +
        `${target.model ? ` model=${target.model}` : ""}` +
        `${target.effort ? ` effort=${target.effort}` : ""}${target.variant ? ` variant=${target.variant}` : ""}` +
        `${argv ? " launch=argv" : ""} terminal=${address} name=${name}` +
        `${where ? ` space="${where}"` : ""}`,
    );

    if (firstMessageSent === false) {
      const waitMs = this.cfg.promptReadyWaitMs ?? 0;
      let delivered = false;
      if (waitMs > 0) {
        const stepMs = Math.min(1500, waitMs);
        const deadline = Date.now() + waitMs;
        while (Date.now() <= deadline) {
          const tail = (await this.hc.tail(address, 30).catch(() => "")).trim();
          if (detectInteractiveMenu(tail) || detectQuotaExhaustion(tail)) break;
          if (isPromptReady(tail)) {
            await this.hc.send(address, prompt);
            await this.beads.note(
              id,
              `[orch] prompt_sent attempt=${attempt} terminal=${address} (immediate post-boot delivery)`,
            );
            delivered = true;
            break;
          }
          if (Date.now() + stepMs > deadline) break;
          await sleep(stepMs);
        }
      }
      if (!delivered) {
        await this.beads.note(
          id,
          `[orch] prompt_pending attempt=${attempt} terminal=${address}: first_message not sent yet (booting or menu); will auto-deliver once ready`,
        );
      }
    } else {
      await this.beads.note(
        id,
        `[orch] prompt_sent attempt=${attempt} terminal=${address}`,
      );
    }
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
