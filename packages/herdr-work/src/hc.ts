import { execFile, spawn } from "node:child_process";
import { randomBytes } from "node:crypto";
import { existsSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";
import { promisify } from "node:util";
import { ORCH_SPACE_ID, type AppSpace, type HcPort, type TermInfo } from "./ports.js";

const execFileP = promisify(execFile);

export { ORCH_SPACE_ID };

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
  agent?: string | null;
  cwd?: string | null;
  parent?: string | null;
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
    agent: t.agent ?? null,
    cwd: t.cwd ?? null,
    parent: t.parent ?? null,
  };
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

  async send(address: string, text: string, opts?: { ifStatus?: "idle" | "working" }): Promise<void> {
    const args = ["send"];
    if (opts?.ifStatus) args.push("--if", opts.ifStatus);
    args.push(address, text);
    await this.exec(args);
  }

  async appSpaces(): Promise<AppSpace[]> {
    const res = await this.rpc([
      { jsonrpc: "2.0", id: 1, method: "hello", params: { generation: 1 } },
      { jsonrpc: "2.0", id: 2, method: "doc.get", params: { name: "herdr-app" } },
    ]);
    const doc = res[1]?.result as { value?: { spaces?: AppSpace[] } | null } | undefined;
    const spaces = doc?.value?.spaces;
    return Array.isArray(spaces) ? spaces : [];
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

  /**
   * Attach a terminal as a tab in the space `spaceId` and label it. The caller picks the
   * space (see space.ts); there is no fallback, an unknown id is an error. Only the
   * orchestrator agent itself (`work handoff`) may be placed in the orchestrator space.
   */
  async attachToSpace(a: { address: string; spaceId: string; tabName: string; allowOrchestrator?: boolean }): Promise<string> {
    const res = await this.rpc([
      { jsonrpc: "2.0", id: 1, method: "hello", params: { generation: 1 } },
      { jsonrpc: "2.0", id: 2, method: "doc.get", params: { name: "herdr-app" } },
    ]);
    const doc = res[1]?.result as { value?: { spaces?: AppSpace[] } | null; version?: number } | undefined;
    const spaces = doc?.value?.spaces;
    const targetSpace = Array.isArray(spaces) ? spaces.find((s) => s.id === a.spaceId) : undefined;
    if (!targetSpace) throw new Error(`herdr-app has no space ${a.spaceId}`);
    if (targetSpace.id === ORCH_SPACE_ID && !a.allowOrchestrator)
      throw new Error("refusing to place an agent in the orchestrator space");

    const whereLabel = `${targetSpace.name || targetSpace.id} · ${a.tabName}`;
    const already = targetSpace.tabs.some((tab) =>
      tab.root?.children?.some((c) => c.content?.terminal === a.address),
    );
    if (already) return whereLabel;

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
          labels: { "herdr.space": targetSpace.id, "herdr.tab": tabId, where: whereLabel },
        },
      },
    ]);
    return whereLabel;
  }
}
