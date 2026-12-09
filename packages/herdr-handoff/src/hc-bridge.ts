import { execFileSync } from "node:child_process";
import { existsSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";
import { getOrInitSession, type HandoffThread, type ProviderKind } from "./types.js";

export function resolveHcBin(): string {
  if (process.env.HERDR_HANDOFF_HC) return process.env.HERDR_HANDOFF_HC;
  const localHc = join(homedir(), ".local", "bin", "hc");
  if (existsSync(localHc)) return localHc;
  return "hc";
}

export interface HcTerminalSummary {
  address: string;
  name?: string;
  agent?: string;
  cwd?: string;
  state?: string;
  status?: string;
}

/**
 * Thin integration bridge to `hc` (herdr-core).
 * `hc` owns terminal lifecycle and attachment; `herdr-handoff` binds those
 * terminals to a logical thread via labels (`herdr.thread`, `herdr.provider`,
 * `herdr.native_session`) while preserving `cwd`/worktree.
 */
export class HcBridge {
  constructor(private readonly bin: string = resolveHcBin()) {}

  listTerminals(): HcTerminalSummary[] {
    const out = execFileSync(this.bin, ["ls", "--json"], {
      encoding: "utf8",
      stdio: ["ignore", "pipe", "pipe"],
    });
    const parsed = JSON.parse(out) as { terminals?: HcTerminalSummary[] };
    return parsed.terminals ?? [];
  }

  /**
   * Open (or resume) an interactive Claude Code or Codex terminal in `hc`
   * inside the thread's exact `cwd`/worktree and label it with the logical thread ID.
   */
  openInteractiveTerminal(params: {
    thread: HandoffThread;
    provider: ProviderKind;
    terminalName?: string;
  }): { address: string; command: string[] } {
    const session = getOrInitSession(params.thread, params.provider);
    const name =
      params.terminalName ?? `${params.thread.id}-${params.provider}`;

    let cliCmd: string[];
    if (params.provider === "claude") {
      cliCmd = session.nativeSessionId
        ? [
            "claude",
            "--dangerously-skip-permissions",
            "--resume",
            session.nativeSessionId,
          ]
        : ["claude", "--dangerously-skip-permissions"];
    } else if (params.provider === "codex") {
      cliCmd = session.nativeSessionId
        ? [
            "codex",
            "--no-daemon",
            "--dangerously-bypass-approvals-and-sandbox",
            "resume",
            session.nativeSessionId,
          ]
        : [
            "codex",
            "--no-daemon",
            "--dangerously-bypass-approvals-and-sandbox",
          ];
    } else if (params.provider === "pi") {
      cliCmd = ["pi"];
    } else if (params.provider === "opencode") {
      cliCmd = ["opencode"];
    } else if (params.provider === "agy") {
      cliCmd = ["agy"];
    } else {
      cliCmd = [params.provider];
    }

    const runArgs = [
      "run",
      "--bg",
      "--json",
      "--cwd",
      params.thread.cwd,
      "--name",
      name,
      "--",
      ...cliCmd,
    ];

    const raw = execFileSync(this.bin, runArgs, {
      encoding: "utf8",
      stdio: ["ignore", "pipe", "pipe"],
    });
    const created = JSON.parse(raw) as { address?: string; id?: string };
    const address = created.address ?? created.id ?? name;

    const labels = [
      `herdr.thread=${params.thread.id}`,
      `herdr.provider=${params.provider}`,
      ...(session.nativeSessionId
        ? [`herdr.native_session=${session.nativeSessionId}`]
        : []),
    ];
    try {
      execFileSync(this.bin, ["label", address, ...labels], {
        encoding: "utf8",
        stdio: ["ignore", "pipe", "pipe"],
      });
    } catch {
      // Non-fatal if hc version doesn't accept a label key
    }

    return { address, command: cliCmd };
  }
}
