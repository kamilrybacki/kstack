#!/usr/bin/env node
import { existsSync, statSync } from "node:fs";
import { homedir } from "node:os";
import { resolve } from "node:path";
import { delegate } from "./delegate.js";
import { DispatchError, dispatch, type DispatchMode } from "./dispatch.js";
import { HandoffError, handoff, type HandoffKind } from "./handoff.js";
import { HcCli } from "./hc.js";
import { resolveMainHost } from "./kstack-config.js";
import { formatLimitsText, readQuotaSnapshot, refreshQuotaSnapshot } from "./quota.js";
import { buildSnapshot } from "./snapshot.js";
import { SplicedockClient, UseJevRouter } from "./splicedock.js";

const HELP = `work - stateless JSON helpers for the herdr orchestrator agent

  work snapshot
        Read-only JSON: {spaces:[{id,name,folder,orchestrator,tabs,terminals}], unplaced:[...]}.
        Terminals carry {address,name,agent,status,turn,cwd,parent}.
  work dispatch --task "<text>" (--space <id|name> | --cwd <dir>) [--to <terminal>]
                [--mode auto|append|queue|new] [--name <n>]
        Hand a task to an agent. auto (default): with --to, append (--if idle) to an
        idle/done agent or queue (--if working) behind a working one; blocked/error is
        refused, never forced. Without --to, start a new agent routed by use-jev, in the
        space folder, pinned into that space. Never uses the orchestrator space; an
        unmatched space is an error that lists the candidates.
        Prints JSON {action, terminal, space, ...}; on failure prints {error, code, ...}
        on stdout and exits nonzero.
  work handoff --task "<text>" [--kind start|delegate] [--from <terminal>] [--reply]
               [--name <n>]
        Give a task to the orchestrator agent in the ◈ Orchestrator space; it picks the
        space and agent (work dispatch). Reuses a live orchestrator (append when idle/done,
        queue when working); starts one from the orchestrator template when none is live;
        a blocked/errored one is refused, never forced. --from defaults to $HC_TERMINAL_ID;
        --reply asks the orchestrator to hc send the placement back to it.
        Prints JSON {action: append|queue|spawn, terminal, space, ...}; on failure
        {error, code, ...} and exits nonzero.
  work limits [--refresh] Show quota limits across all providers (quota-axi)
  work delegate "<subtask>" --parent TASK_ID [--cwd DIR] [--name N]
        Start one subtask worker on the model/effort use-jev routes for it, as a child
        of the calling terminal ($HC_TERMINAL_ID), so \`hc wait --children\` covers it.
        Prints JSON {address, provider, model, effort}.

Env: WORK_HOST (default: KSTACK_MAIN_HOST), KSTACK_SPLICEDOCK_URL,
     SPLICEDOCK_MCP_TOKEN or ~/.config/splicedock/token.
     KSTACK_* keys also read from ~/.config/kstack/env (env wins)`;

function parseArgs(argv: string[]) {
  const pos: string[] = [];
  const flags: Record<string, string | boolean> = {};
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i]!;
    if (a.startsWith("--")) {
      const key = a.slice(2);
      const next = argv[i + 1];
      if (next !== undefined && !next.startsWith("--") && !["refresh", "reply"].includes(key)) {
        flags[key] = next;
        i++;
      } else flags[key] = true;
    } else pos.push(a);
  }
  return { pos, flags };
}

function checkDir(dir: string): string {
  const abs = resolve(dir);
  if (!existsSync(abs) || !statSync(abs).isDirectory()) throw new Error(`Not a directory: ${abs}`);
  return abs;
}

const str = (v: string | boolean | undefined): string | undefined => (typeof v === "string" ? v : undefined);

async function runDispatch(flags: Record<string, string | boolean>): Promise<void> {
  const task = str(flags.task);
  try {
    if (task === undefined) throw new DispatchError("empty_task", "--task is required");
    const cwd = str(flags.cwd);
    const to = str(flags.to);
    const space = str(flags.space);
    const name = str(flags.name);
    const mode = str(flags.mode);
    const res = await dispatch(
      { router: new UseJevRouter(new SplicedockClient()), hc: new HcCli(), currentHost: resolveMainHost() },
      {
        task,
        ...(to ? { to } : {}),
        ...(space ? { space } : {}),
        ...(cwd ? { cwd: checkDir(cwd) } : {}),
        ...(mode ? { mode: mode as DispatchMode } : {}),
        ...(name ? { name } : {}),
      },
    );
    console.log(JSON.stringify(res));
  } catch (e) {
    const err =
      e instanceof DispatchError
        ? { error: e.message, code: e.code, ...e.detail }
        : { error: e instanceof Error ? e.message : String(e), code: "failed" };
    console.log(JSON.stringify(err));
    process.exitCode = 1;
  }
}

async function runHandoff(flags: Record<string, string | boolean>): Promise<void> {
  try {
    const task = str(flags.task);
    if (task === undefined) throw new HandoffError("empty_task", "--task is required");
    const kind = str(flags.kind);
    const from = str(flags.from) ?? process.env.HC_TERMINAL_ID;
    const name = str(flags.name);
    const res = await handoff(
      { hc: new HcCli(), home: homedir() },
      {
        task,
        ...(kind ? { kind: kind as HandoffKind } : {}),
        ...(from ? { from } : {}),
        ...(flags.reply === true ? { reply: true } : {}),
        ...(name ? { name } : {}),
      },
    );
    console.log(JSON.stringify(res));
  } catch (e) {
    const err =
      e instanceof HandoffError
        ? { error: e.message, code: e.code, ...e.detail }
        : { error: e instanceof Error ? e.message : String(e), code: "failed" };
    console.log(JSON.stringify(err));
    process.exitCode = 1;
  }
}

async function main(): Promise<void> {
  const { pos, flags } = parseArgs(process.argv.slice(2));
  const cmd = pos[0];

  if (flags.help || cmd === "help" || !cmd) return void console.log(HELP);

  if (cmd === "snapshot") {
    const hc = new HcCli();
    const [spaces, terms] = await Promise.all([hc.appSpaces(), hc.list()]);
    return void console.log(JSON.stringify(buildSnapshot(spaces, terms)));
  }

  if (cmd === "dispatch") return runDispatch(flags);

  if (cmd === "handoff") return runHandoff(flags);

  if (cmd === "limits" || cmd === "quotas") {
    const snap = flags.refresh ? await refreshQuotaSnapshot() : readQuotaSnapshot();
    return void console.log(formatLimitsText(snap));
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

  throw new Error(`Unknown command "${cmd}". Run: work help`);
}

main().catch((e) => {
  console.error(e instanceof Error ? e.message : String(e));
  process.exit(1);
});
