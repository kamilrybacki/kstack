import { accessSync, constants } from "node:fs";
import { homedir } from "node:os";
import { delimiter, dirname, join } from "node:path";

function isExecutable(path: string): boolean {
  try {
    accessSync(path, constants.X_OK);
    return true;
  } catch {
    return false;
  }
}

/**
 * Pick the binary for a provider CLI. Order: explicit env override, then
 * `<home>/.local/bin/<name>` (where kstack installs user-prefix CLIs, and
 * where a server launched with a minimal PATH will not look), then the bare
 * name so the normal PATH lookup still applies.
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
  const parts = (env.PATH ?? "").split(delimiter).filter(Boolean);
  for (const extra of [join(home, ".local", "bin"), dirname(nodeExec)]) {
    if (!parts.includes(extra)) parts.push(extra);
  }
  return { ...env, PATH: parts.join(delimiter) };
}
