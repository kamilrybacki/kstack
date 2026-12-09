import { execFile } from "node:child_process";
import { existsSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";
import { promisify } from "node:util";
import type { HcPort, TermInfo } from "./ports.js";

const execFileP = promisify(execFile);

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

export class HcCli implements HcPort {
  constructor(private readonly bin: string = resolveHc()) {}

  private async exec(args: string[]): Promise<string> {
    const { stdout } = await execFileP(this.bin, args, { maxBuffer: 8 * 1024 * 1024, timeout: 30_000 });
    return stdout;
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
  }): Promise<{ address: string }> {
    const args = ["run", "--bg", "--json", "--name", a.name, "--cwd", a.cwd, "--outlive-parent"];
    for (const [k, v] of Object.entries(a.labels)) args.push("--label", `${k}=${v}`);
    if (a.parent) args.push("--parent", a.parent);
    else args.push("--no-parent");
    args.push(a.template, a.prompt);
    const out = JSON.parse(await this.exec(args)) as { address?: string };
    if (!out.address) throw new Error(`hc run returned no address: ${JSON.stringify(out)}`);
    return { address: out.address };
  }

  async tail(address: string, lines: number): Promise<string> {
    const out = await this.exec(["read", address]);
    return out.split("\n").slice(-lines).join("\n");
  }

  async kill(address: string): Promise<void> {
    await this.exec(["kill", address]);
  }
}
