import { execFile, spawn } from "node:child_process";
import { randomBytes } from "node:crypto";
import { existsSync } from "node:fs";
import { homedir } from "node:os";
import { join, resolve } from "node:path";
import { promisify } from "node:util";
import type { HcPort, TermInfo } from "./ports.js";

const execFileP = promisify(execFile);

export const ORCH_SPACE_ID = "sp0000000000000000000000000000orch";

export function resolveHc(): string {
  if (process.env.WORK_HC) return process.env.WORK_HC;
  const local = join(homedir(), ".local", "bin", "hc");
  return existsSync(local) ? local : "hc";
}

interface RawTerm {
  address: string;
  name?: string | null;
  state?: string;
  status?: string | { state?: string } | null;
  turn?: number;
  exit_code?: number | null;
}

function norm(t: RawTerm): TermInfo {
  const status = typeof t.status === "string" ? t.status : (t.status?.state ?? null);
  return {
    address: t.address,
    name: t.name ?? null,
    state: t.state ?? "live",
    status,
    turn: t.turn ?? 0,
    exitCode: t.exit_code ?? null,
  };
}

interface HerdrSpace {
  id: string;
  name: string;
  folder: string;
  tabs: Array<{
    id: string;
    name: string;
    root: {
      id: string;
      type: string;
      children: Array<{ id: string; type: string; content: { terminal: string } }>;
    };
  }>;
}

export class HcCli implements HcPort {
  constructor(private readonly bin: string = resolveHc()) {}

  private async exec(args: string[]): Promise<string> {
    const { stdout } = await execFileP(this.bin, args, {
      maxBuffer: 8 * 1024 * 1024,
      timeout: 90_000,
    });
    return stdout;
  }

  private async rpc(requests: Array<Record<string, unknown>>): Promise<Array<Record<string, unknown>>> {
    return new Promise((resolvePromise, rejectPromise) => {
      const child = spawn(this.bin, ["connect"], { stdio: ["pipe", "pipe", "pipe"] });
      let out = "";
      let err = "";
      child.stdout.on("data", (d: Buffer) => (out += d.toString("utf8")));
      child.stderr.on("data", (d: Buffer) => (err += d.toString("utf8")));
      child.on("error", rejectPromise);
      child.on("close", (code) => {
        if (code !== 0 && !out.trim()) {
          rejectPromise(new Error(err.trim() || `hc connect exited ${code}`));
          return;
        }
        try {
          const lines = out
            .split(/\r?\n/)
            .map((l) => l.trim())
            .filter(Boolean)
            .map((l) => JSON.parse(l) as Record<string, unknown>);
          resolvePromise(lines);
        } catch (e) {
          rejectPromise(e);
        }
      });
      child.stdin.write(requests.map((r) => JSON.stringify(r)).join("\n") + "\n");
      child.stdin.end();
    });
  }

  async list(): Promise<TermInfo[]> {
    const out = JSON.parse(await this.exec(["ls", "--all", "--json"])) as { terminals?: RawTerm[] };
    return (out.terminals ?? []).map(norm);
  }

  async get(address: string): Promise<TermInfo> {
    return norm(JSON.parse(await this.exec(["get", address, "--json"])) as RawTerm);
  }

  async run(a: {
    template: string;
    prompt: string;
    name: string;
    cwd: string;
    labels: Record<string, string>;
    parent?: string;
    /** Raw agent argv run after `--` instead of the template (routed model/effort). */
    argv?: string[];
    /** Keep running when the parent terminal ends (default true). */
    outliveParent?: boolean;
  }): Promise<{ address: string; firstMessageSent?: boolean }> {
    const args = ["run", "--bg", "--json", "--name", a.name, "--cwd", a.cwd];
    if (a.outliveParent !== false) args.push("--outlive-parent");
    for (const [k, v] of Object.entries(a.labels)) args.push("--label", `${k}=${v}`);
    if (a.parent) args.push("--parent", a.parent);
    else args.push("--no-parent");
    if (a.argv && a.argv.length > 0) args.push("--", ...a.argv);
    else args.push(a.template, a.prompt);
    const out = JSON.parse(await this.exec(args)) as {
      address?: string;
      first_message?: { sent?: boolean };
    };
    if (!out.address) throw new Error(`hc run returned no address: ${JSON.stringify(out)}`);
    return {
      address: out.address,
      firstMessageSent: out.first_message?.sent,
    };
  }

  async send(address: string, text: string): Promise<void> {
    await this.exec(["send", address, text]);
  }

  async tail(address: string, lines: number): Promise<string> {
    const out = await this.exec(["read", address]);
    return out.split("\n").slice(-lines).join("\n");
  }

  async kill(address: string): Promise<void> {
    await this.exec(["kill", address]);
  }

  async rm(address: string): Promise<void> {
    await this.exec(["rm", address]);
  }

  async detachFromSpace(address: string): Promise<void> {
    const res = await this.rpc([
      { jsonrpc: "2.0", id: 1, method: "hello", params: { generation: 1 } },
      { jsonrpc: "2.0", id: 2, method: "doc.get", params: { name: "herdr-app" } },
    ]);
    const doc = res[1]?.result as { value?: { spaces?: HerdrSpace[] } | null; version?: number } | undefined;
    const spaces = doc?.value?.spaces;
    if (!Array.isArray(spaces)) return;

    let changed = false;
    for (const s of spaces) {
      const before = s.tabs.length;
      s.tabs = s.tabs.filter(
        (tab) => !tab.root?.children?.some((c) => c.content?.terminal === address),
      );
      if (s.tabs.length !== before) changed = true;
    }
    if (!changed) return;

    await this.rpc([
      { jsonrpc: "2.0", id: 1, method: "hello", params: { generation: 1 } },
      {
        jsonrpc: "2.0",
        id: 2,
        method: "doc.set",
        params: { name: "herdr-app", value: doc!.value, version: doc!.version ?? 0 },
      },
    ]);
  }

  /**
   * Attach a newly spawned terminal as a tab in the project's matching `herdr.space`
   * (by `folder === resolve(cwd)`), falling back to the `◈ Orchestrator` space so
   * every dispatched agent shows up in the right Ovis sidebar space immediately.
   */
  async attachToSpace(a: {
    address: string;
    cwd: string;
    tabName: string;
  }): Promise<string | null> {
    const absCwd = resolve(a.cwd);
    const res = await this.rpc([
      { jsonrpc: "2.0", id: 1, method: "hello", params: { generation: 1 } },
      { jsonrpc: "2.0", id: 2, method: "doc.get", params: { name: "herdr-app" } },
    ]);
    const doc = res[1]?.result as { value?: { spaces?: HerdrSpace[] } | null; version?: number } | undefined;
    const spaces = doc?.value?.spaces;
    if (!Array.isArray(spaces) || spaces.length === 0) return null;

    // Match exact project folder first, otherwise fall back to ◈ Orchestrator space
    const targetSpace =
      spaces.find((s) => s.folder && resolve(s.folder) === absCwd) ??
      spaces.find((s) => s.id === ORCH_SPACE_ID) ??
      spaces[0]!;

    // Avoid duplicate attachment if terminal is already in a tab
    const already = targetSpace.tabs.some((tab) =>
      tab.root?.children?.some((c) => c.content?.terminal === a.address),
    );
    if (already) return targetSpace.name || targetSpace.id;

    const hex = randomBytes(16).toString("hex");
    const tabId = `tb${hex}`;
    const paneId = `p${hex}`;
    targetSpace.tabs.push({
      id: tabId,
      name: a.tabName,
      root: {
        id: tabId,
        type: "row",
        children: [{ id: paneId, type: "block", content: { terminal: a.address } }],
      },
    });

    const whereLabel = `${targetSpace.name || "Orchestrator"} · ${a.tabName}`;

    await this.rpc([
      { jsonrpc: "2.0", id: 1, method: "hello", params: { generation: 1 } },
      {
        jsonrpc: "2.0",
        id: 2,
        method: "doc.set",
        params: { name: "herdr-app", value: doc!.value, version: doc!.version ?? 0 },
      },
      {
        jsonrpc: "2.0",
        id: 3,
        method: "terminal.label",
        params: {
          terminal: a.address,
          labels: {
            "herdr.space": targetSpace.id,
            "herdr.tab": tabId,
            where: whereLabel,
          },
        },
      },
    ]);

    return whereLabel;
  }
}
