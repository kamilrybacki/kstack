#!/usr/bin/env node
import { execFile } from "node:child_process";
import { existsSync, statSync } from "node:fs";
import { createInterface } from "node:readline";
import { resolve } from "node:path";
import { promisify } from "node:util";
import { delegate } from "./delegate.js";
import { HcCli, resolveHc } from "./hc.js";
import { resolveMainHost } from "./kstack-config.js";
import {
  decodeDescription,
  loadPreferredProvider,
  normalizeProvider,
  Orchestrator,
  ORCH_LABEL,
  savePreferredProvider,
  SUPPORTED_PROVIDERS,
} from "./orchestrator.js";
import type { OrchestratorConfig } from "./ports.js";
import { formatLimitsText, QuotaAxiCache, readQuotaSnapshot, refreshQuotaSnapshot } from "./quota.js";
import { SplicedockBeads, SplicedockClient, SplicedockHandoff, UseJevRouter } from "./splicedock.js";
import { runLimitsTui, runTui } from "./tui.js";

const execFileP = promisify(execFile);

const HELP = `work - one entry point for orchestrating agent work

  work "<what you want done>" [--cwd DIR] [--provider P] [--review] [--priority N]
        Queue a task. The daemon picks it up, asks use-jev which model/host fits
        (honoring --provider or saved preferred provider if quota allows), and starts it in hc.
  work prefer [claude|codex|opencode|pi|auto]
        Show or set the default preferred provider for new tasks.
  work                   Full-screen TUI dashboard (live tasks + input prompt)
  work tui [--cwd DIR]   Explicitly launch the TUI dashboard
  work repl              Plain line-oriented prompt (no ANSI TUI)
  work ls                Tasks and their agents
  work limits [--refresh] Show quota limits across all providers (quota-axi)
  work cancel <taskId>   Stop and cancel a task (kills hc terminals, removes Ovis tab, closes Beads task & subtasks)
  work open              Start the 'orch' hc terminal running the TUI (hc attach orch / Ovis)
  work daemon [--interval S] [--max N] [--attempts N]
                         Dispatch and monitor queued tasks (run by systemd)
  work once              One dispatch/monitor pass, then exit
  work delegate "<subtask>" --parent TASK_ID [--cwd DIR] [--name N]
        Supervisors: start one subtask worker on the model/effort use-jev routes
        for it, as a child of the calling terminal ($HC_TERMINAL_ID), so
        \`hc wait --children\` covers it. Prints JSON {address, provider, model, effort}.

Env: WORK_HOST (default: KSTACK_MAIN_HOST), WORK_PARENT (default orch), WORK_MAX (3),
     WORK_ATTEMPTS (3), KSTACK_SPLICEDOCK_URL, SPLICEDOCK_MCP_TOKEN or ~/.config/splicedock/token.
     KSTACK_* keys also read from ~/.config/kstack/env (env wins)`;

function parseArgs(argv: string[]) {
  const pos: string[] = [];
  const flags: Record<string, string | boolean> = {};
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i]!;
    if (a.startsWith("--")) {
      const key = a.slice(2);
      const next = argv[i + 1];
      if (next !== undefined && !next.startsWith("--") && !["review", "refresh", "watch"].includes(key)) {
        flags[key] = next;
        i++;
      } else flags[key] = true;
    } else pos.push(a);
  }
  return { pos, flags };
}

function build(over: Partial<OrchestratorConfig> = {}) {
  const sd = new SplicedockClient();
  const beads = new SplicedockBeads(sd);
  const hc = new HcCli();
  const cfg: OrchestratorConfig = {
    maxParallel: Number(process.env.WORK_MAX ?? 3),
    maxAttempts: Number(process.env.WORK_ATTEMPTS ?? 3),
    currentHost: resolveMainHost(),
    promptReadyWaitMs: Number(process.env.WORK_PROMPT_WAIT_MS ?? 8000),
    ...over,
  };
  return {
    beads,
    hc,
    cfg,
    orch: new Orchestrator(
      beads,
      new UseJevRouter(sd),
      hc,
      cfg,
      new SplicedockHandoff(sd),
      new QuotaAxiCache(),
    ),
  };
}

function checkDir(dir: string): string {
  const abs = resolve(dir);
  if (!existsSync(abs) || !statSync(abs).isDirectory()) throw new Error(`Not a directory: ${abs}`);
  return abs;
}

async function listTasks() {
  const { beads, hc } = build();
  const terms = await hc.list();
  const rows: string[] = [];
  for (const status of ["in_progress", "open", "blocked"]) {
    for (const i of await beads.list({ labels: [ORCH_LABEL], status })) {
      const t = terms.filter((x) => x.name?.startsWith(`w-${i.id}`)).at(-1);
      const where = t ? `${t.address} ${t.state}${t.status ? `/${t.status}` : ""}` : "-";
      const cwd = decodeDescription((await beads.show(i.id)).description).meta?.cwd ?? "?";
      rows.push(`${i.id.padEnd(12)} ${status.padEnd(12)} ${where.padEnd(22)} ${cwd}  ${i.title}`);
    }
  }
  return rows.length ? rows.join("\n") : "No active orchestrator tasks.";
}

async function repl(): Promise<void> {
  const { orch } = build();
  let cwd = process.cwd();
  const rl = createInterface({ input: process.stdin, output: process.stdout, prompt: "work> " });
  console.log(`Type what you want done; it is queued and dispatched. /help for commands. cwd=${cwd}`);
  rl.prompt();
  for await (const raw of rl) {
    const line = raw.trim();
    try {
      if (!line) {
        /* nothing */
      } else if (line === "/quit" || line === "/exit") {
        break;
      } else if (line === "/help") {
        console.log("/ls  list tasks   /cd DIR  directory for new tasks   /quit\nAppend ' !review' to queue a review task after it finishes.");
      } else if (line === "/ls") {
        console.log(await listTasks());
      } else if (line.startsWith("/cd ")) {
        cwd = checkDir(line.slice(4).trim());
        console.log(`cwd=${cwd}`);
      } else if (line.startsWith("/")) {
        console.log("Unknown command; /help");
      } else {
        const review = / !review$/.test(line);
        const text = review ? line.replace(/ !review$/, "") : line;
        const id = await orch.submit(text, { cwd, review });
        console.log(`queued ${id} (cwd=${cwd}${review ? ", review" : ""})`);
      }
    } catch (e) {
      console.log(`error: ${e instanceof Error ? e.message : String(e)}`);
    }
    rl.prompt();
  }
}

async function daemon(flags: Record<string, string | boolean>): Promise<void> {
  const interval = Number(typeof flags.interval === "string" ? flags.interval : 15) * 1000;
  const { orch, hc, cfg } = build({
    ...(typeof flags.max === "string" ? { maxParallel: Number(flags.max) } : {}),
    ...(typeof flags.attempts === "string" ? { maxAttempts: Number(flags.attempts) } : {}),
  });
  const parentName = process.env.WORK_PARENT ?? "orch";
  console.log(`[work] daemon up: interval=${interval / 1000}s max=${cfg.maxParallel} attempts=${cfg.maxAttempts}`);
  let stop = false;
  for (const s of ["SIGINT", "SIGTERM"] as const) process.on(s, () => (stop = true));
  while (!stop) {
    try {
      const live = (await hc.list()).find((t) => t.name === parentName && t.state === "live");
      cfg.parentTerminal = live ? parentName : undefined;
      const r = await orch.tick();
      const line = Object.entries(r).filter(([, v]) => v.length).map(([k, v]) => `${k}=${v.join(",")}`).join(" ");
      if (line) console.log(`[work] ${new Date().toISOString()} ${line}`);
    } catch (e) {
      console.error(`[work] tick failed: ${e instanceof Error ? e.message : String(e)}`);
    }
    await new Promise((r) => setTimeout(r, interval));
  }
}

async function main(): Promise<void> {
  const { pos, flags } = parseArgs(process.argv.slice(2));
  const cmd = pos[0];

  if (flags.help || cmd === "help") return void console.log(HELP);
  if (cmd === "daemon") return daemon(flags);
  if (cmd === "tui" || (!cmd && process.stdin.isTTY)) {
    const { orch, beads, hc } = build();
    const cwd = typeof flags.cwd === "string" ? checkDir(flags.cwd) : process.cwd();
    return runTui({ orch, beads, hc, initialCwd: cwd });
  }
  if (cmd === "repl") return repl();
  if (!cmd) return void console.log(HELP);

  if (cmd === "ls") return void console.log(await listTasks());

  if (cmd === "limits" || cmd === "quotas") {
    if (flags.watch) return runLimitsTui();
    const snap = flags.refresh ? await refreshQuotaSnapshot() : readQuotaSnapshot();
    return void console.log(formatLimitsText(snap));
  }

  if (cmd === "prefer") {
    const arg = pos[1];
    if (!arg) return void console.log(`Preferred provider: ${loadPreferredProvider() ?? "auto"}`);
    const clean = arg.trim().toLowerCase();
    if (clean === "auto" || clean === "none" || clean === "default") {
      savePreferredProvider(undefined);
      return void console.log("Preferred provider set to: auto");
    }
    const norm = normalizeProvider(clean);
    if (!norm) throw new Error(`Unknown provider "${arg}". Supported: ${SUPPORTED_PROVIDERS.join(", ")}, auto`);
    savePreferredProvider(norm);
    return void console.log(`Preferred provider set to: ${norm}`);
  }

  if (cmd === "cancel" || cmd === "stop" || cmd === "rm") {
    const taskId = pos[1];
    if (!taskId) throw new Error("Usage: work cancel <taskId>");
    const { orch } = build();
    const res = await orch.cancel(taskId);
    console.log(
      `Cancelled ${taskId} (killed terminals: ${res.killedTerminals.join(", ") || "none"}, closed subtasks: ${res.closedSubtasks.length})`,
    );
    return;
  }

  if (cmd === "delegate") {
    const text = pos.slice(1).join(" ");
    if (!text || typeof flags.parent !== "string")
      throw new Error('Usage: work delegate "<subtask>" --parent TASK_ID [--cwd DIR] [--name N]');
    const sd = new SplicedockClient();
    const res = await delegate(
      { router: new UseJevRouter(sd), hc: new HcCli(), currentHost: resolveMainHost() },
      {
        text,
        parentTask: flags.parent,
        cwd: checkDir(typeof flags.cwd === "string" ? flags.cwd : process.cwd()),
        ...(typeof flags.name === "string" ? { name: flags.name } : {}),
        ...(process.env.HC_TERMINAL_ID ? { parentTerminal: process.env.HC_TERMINAL_ID } : {}),
      },
    );
    return void console.log(JSON.stringify(res));
  }

  if (cmd === "once") {
    const { orch, hc, cfg } = build();
    const parentName = process.env.WORK_PARENT ?? "orch";
    const live = (await hc.list()).find((t) => t.name === parentName && t.state === "live");
    cfg.parentTerminal = live ? parentName : undefined;
    return void console.log(JSON.stringify(await orch.tick()));
  }

  if (cmd === "open") {
    const hc = resolveHc();
    const name = process.env.WORK_PARENT ?? "orch";
    const { stdout } = await execFileP(hc, ["ls", "--json"]);
    const exists = (JSON.parse(stdout) as { terminals?: Array<{ name?: string }> }).terminals?.some((t) => t.name === name);
    if (exists) return void console.log(`Terminal '${name}' already runs: hc attach ${name}`);
    const entry = process.argv[1]!;
    const out = await execFileP(hc, ["run", "--bg", "--json", "--no-parent", "--keep", "--name", name, "--cwd", process.cwd(), "--", process.execPath, entry, "tui"]);
    return void console.log(`Started '${name}' (TUI): ${out.stdout.trim()}\nAttach: hc attach ${name} (or open it in Ovis)`);
  }

  // Anything else is a task: `work "do X"`
  const text = pos.join(" ");
  const { orch } = build();
  const cwd = checkDir(typeof flags.cwd === "string" ? flags.cwd : process.cwd());
  const rawPref =
    typeof flags.provider === "string"
      ? flags.provider
      : typeof flags.prefer === "string"
        ? flags.prefer
        : undefined;
  const preferredProvider = rawPref ? normalizeProvider(rawPref) : loadPreferredProvider();
  const id = await orch.submit(text, {
    cwd,
    review: flags.review === true,
    priority: typeof flags.priority === "string" ? Number(flags.priority) : undefined,
    preferredProvider,
  });
  console.log(
    `queued ${id} (cwd=${cwd}${preferredProvider ? `, prefer=${preferredProvider}` : ""}). Follow it: work ls`,
  );
}

main().catch((e) => {
  console.error(e instanceof Error ? e.message : String(e));
  process.exit(1);
});
