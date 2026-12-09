import { existsSync, readFileSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";

/**
 * Shared kstack config contract: environment variables win, then the fallback
 * file `${XDG_CONFIG_HOME:-~/.config}/kstack/env` (KEY=VALUE lines, `#` comments,
 * optional surrounding single/double quotes on the value). No real-value defaults.
 */

export type KstackEnv = Readonly<Record<string, string | undefined>>;

export interface KstackConfigSource {
  /** Defaults to process.env. Injected in tests. */
  env?: KstackEnv;
  /** Defaults to kstackConfigPath(env). Injected in tests. */
  file?: string;
}

export function kstackConfigPath(env: KstackEnv = process.env): string {
  const base = env.XDG_CONFIG_HOME || join(homedir(), ".config");
  return join(base, "kstack", "env");
}

export function parseKstackEnvFile(text: string): Record<string, string> {
  const out: Record<string, string> = {};
  for (const raw of text.split(/\r?\n/)) {
    const line = raw.trim().replace(/^export\s+/, "");
    if (!line || line.startsWith("#")) continue;
    const eq = line.indexOf("=");
    if (eq <= 0) continue;
    const key = line.slice(0, eq).trim();
    let value = line.slice(eq + 1).trim();
    const quote = value[0];
    if ((quote === '"' || quote === "'") && value.length >= 2 && value.endsWith(quote)) {
      value = value.slice(1, -1);
    }
    out[key] = value;
  }
  return out;
}

function loadKstackFile(file: string): Record<string, string> {
  if (!existsSync(file)) return {};
  return parseKstackEnvFile(readFileSync(file, "utf8"));
}

/** Env value (if non-empty) else file value, else undefined. */
export function readKstackValue(key: string, src: KstackConfigSource = {}): string | undefined {
  const env = src.env ?? process.env;
  const fromEnv = env[key]?.trim();
  if (fromEnv) return fromEnv;
  const file = src.file ?? kstackConfigPath(env);
  const fromFile = loadKstackFile(file)[key]?.trim();
  return fromFile || undefined;
}

export function requireKstackValue(key: string, src: KstackConfigSource = {}): string {
  const value = readKstackValue(key, src);
  if (value) return value;
  const file = src.file ?? kstackConfigPath(src.env ?? process.env);
  throw new Error(
    `Missing required config ${key}: set it in the environment or add ${key}=... to ${file}`,
  );
}

/** herdr machine name of the homelab host: WORK_HOST, then KSTACK_MAIN_HOST, else error. */
export function resolveMainHost(src: KstackConfigSource = {}): string {
  const workHost = (src.env ?? process.env).WORK_HOST?.trim();
  if (workHost) return workHost;
  return requireKstackValue("KSTACK_MAIN_HOST", src);
}
