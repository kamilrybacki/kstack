import { accessSync, constants, statSync } from "node:fs";
import { homedir } from "node:os";
import { delimiter, dirname, join } from "node:path";

const DEFAULT_PATH = ["/usr/local/bin", "/usr/bin", "/bin"].join(delimiter);

function isExecutable(path: string): boolean {
  try {
    if (!statSync(path).isFile()) return false;
    accessSync(path, constants.X_OK);
    return true;
  } catch {
    return false;
  }
}

/**
 * Pick the binary for a provider CLI. Order: explicit env override, then
 * `<home>/.local/bin/<name>` (where kstack installs user-prefix CLIs, so the
 * handoff runs the same copy as the operator's terminal; deliberately ahead of
 * PATH because a server with a minimal PATH would otherwise find a different
 * system copy), then the bare name.
 */
export function resolveCliBin(
  name: string,
  envVar: string,
  env: NodeJS.ProcessEnv = process.env,
  home: string = homedir(),
): string {
  const override = env[envVar];
  if (override) return override;
  const local = join(home, ".local", "bin", name);
  return isExecutable(local) ? local : name;
}

/**
 * Environment for a spawned provider CLI. Some CLIs are `#!/usr/bin/env node`
 * scripts, so the child needs `~/.local/bin` and the directory of the running
 * node on PATH even when the server itself was started with a minimal PATH.
 * Existing entries keep priority; the extras are only appended.
 */
export function cliSpawnEnv(
  env: NodeJS.ProcessEnv = process.env,
  home: string = homedir(),
  nodeExec: string = process.execPath,
): NodeJS.ProcessEnv {
  const parts = (env.PATH ?? DEFAULT_PATH).split(delimiter).filter(Boolean);
  for (const extra of [join(home, ".local", "bin"), dirname(nodeExec)]) {
    if (!parts.includes(extra)) parts.push(extra);
  }
  return { ...env, PATH: parts.join(delimiter) };
}
