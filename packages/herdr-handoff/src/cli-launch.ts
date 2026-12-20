import { cliSpawnEnv, resolveCliBin } from "./cli-bin.js";

/** POSIX single-quote a string for use inside an `sh -c` command line. */
export function shellQuote(value: string): string {
  return `'${value.replace(/'/g, `'\\''`)}'`;
}

export interface CliLaunchRequest {
  /** Provider CLI name, e.g. `codex`. */
  name: string;
  /** Env var that overrides the binary path, e.g. `HERDR_HANDOFF_CODEX_BIN`. */
  envVar: string;
  /** Binary passed explicitly to the adapter; wins over everything. */
  explicitBin?: string;
  args: string[];
  /** Working directory on the machine that runs the CLI. */
  cwd: string;
  env?: NodeJS.ProcessEnv;
  home?: string;
  nodeExec?: string;
}

export interface CliLaunch {
  command: string;
  args: string[];
  /** Local cwd for spawn; undefined when the CLI runs on a remote host. */
  cwd: string | undefined;
  env: NodeJS.ProcessEnv;
  remote: boolean;
}

const SSH_TARGET = /^[A-Za-z0-9_][A-Za-z0-9._@:-]*$/;

/**
 * Decide how to start a provider CLI.
 *
 * Default: spawn it locally. When `HERDR_HANDOFF_REMOTE_SSH` names a host, the
 * server does not have the CLIs itself (e.g. the in-cluster MCP container), so
 * the same command line runs on that host over ssh: the prompt still goes in
 * over stdin and JSON events still come back over stdout, so the adapters'
 * parsing is unchanged. The host resolves the binary from its own PATH
 * (`~/.local/bin` first) unless an override env var / explicit bin is given.
 */
export function planCliLaunch(req: CliLaunchRequest): CliLaunch {
  const env = req.env ?? process.env;
  const target = env.HERDR_HANDOFF_REMOTE_SSH;

  if (!target) {
    return {
      command:
        req.explicitBin ?? resolveCliBin(req.name, req.envVar, env, req.home),
      args: req.args,
      cwd: req.cwd,
      env: cliSpawnEnv(env, req.home, req.nodeExec),
      remote: false,
    };
  }

  if (!SSH_TARGET.test(target)) {
    throw new Error(
      `HERDR_HANDOFF_REMOTE_SSH must be a plain host alias or user@host, got ${JSON.stringify(target)}`,
    );
  }

  const bin = req.explicitBin ?? env[req.envVar] ?? req.name;
  const remoteCmd =
    `cd ${shellQuote(req.cwd)} && PATH="$HOME/.local/bin:$PATH" exec ` +
    [bin, ...req.args].map(shellQuote).join(" ");
  const config = env.HERDR_HANDOFF_SSH_CONFIG;

  return {
    command: env.HERDR_HANDOFF_SSH_BIN || "ssh",
    args: [
      ...(config ? ["-F", config] : []),
      "-o",
      "BatchMode=yes",
      "-o",
      "ConnectTimeout=8",
      target,
      remoteCmd,
    ],
    cwd: undefined,
    env,
    remote: true,
  };
}
