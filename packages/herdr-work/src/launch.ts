/**
 * Raw agent command lines for routed launches.
 *
 * hc templates do not forward extra arguments (`hc run pi --model x` runs plain `pi`),
 * so a routed model/effort can only reach the agent through a raw argv after `--`.
 * The argv keeps the templates' environment setup (PATH, Splicedock token).
 */
import { readFileSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";
import type { Target } from "./ports.js";

/** Same environment setup the hc templates run before `exec`. */
export const ENV_SETUP =
  'export PATH="$HOME/.local/bin:$PATH"; ' +
  '[ -r "$HOME/.config/splicedock/token" ] && ' +
  'export SPLICEDOCK_MCP_TOKEN="$(tr -d \'[:space:]\' < "$HOME/.config/splicedock/token")"; ' +
  '{ agent-trust "$PWD"; } >/dev/null 2>&1; exec "$@"';

const CLAUDE_EFFORTS = ["low", "medium", "high", "xhigh", "max"];
const CODEX_EFFORTS = ["minimal", "low", "medium", "high", "xhigh"];
const PI_THINKING = ["off", "minimal", "low", "medium", "high", "xhigh", "max"];

/** Map an effort onto a CLI's accepted set: unknown efforts are dropped, extremes clamp. */
function clampEffort(effort: string | undefined, allowed: string[]): string | undefined {
  if (!effort) return undefined;
  const e = effort.toLowerCase();
  if (allowed.includes(e)) return e;
  if (e === "minimal" || e === "off") return allowed[0];
  if (e === "max" || e === "xhigh") return allowed[allowed.length - 1];
  return undefined;
}

function bin(name: string): string {
  return join(homedir(), ".local", "bin", name);
}

type FlagBuilder = (t: Target, prompt: string) => string[];

const BUILDERS: Record<string, FlagBuilder> = {
  claude: (t, p) => {
    const e = clampEffort(t.effort ?? t.variant, CLAUDE_EFFORTS);
    return [
      bin("claude"),
      "--dangerously-skip-permissions",
      ...(t.model ? ["--model", t.model] : []),
      ...(e ? ["--effort", e] : []),
      p,
    ];
  },
  codex: (t, p) => {
    const e = clampEffort(t.effort ?? t.variant, CODEX_EFFORTS);
    return [
      bin("codex"),
      "--no-daemon",
      "--dangerously-bypass-approvals-and-sandbox",
      ...(t.model ? ["-m", t.model] : []),
      ...(e ? ["-c", `model_reasoning_effort="${e}"`] : []),
      p,
    ];
  },
  // The interactive TUI remains live after answering and never reports a turn to hc.
  opencode: (t, p) => [
    bin("opencode"), "run",
    ...(t.model ? ["-m", t.model] : []),
    ...(t.variant ? ["--variant", t.variant] : []),
    "--", p,
  ],
  pi: (t, p) => {
    const e = clampEffort(t.effort ?? t.variant, PI_THINKING);
    return [bin("pi"), ...(t.model ? ["--model", t.model] : []), ...(e ? ["--thinking", e] : []), p];
  },
};

function builderFor(t: Target): FlagBuilder | undefined {
  if (t.template === "reviewer") return BUILDERS.codex;
  return BUILDERS[t.template] ?? BUILDERS[t.provider];
}

/**
 * The raw argv that launches `target` with its routed model and effort, or null when
 * nothing needs forwarding (or the provider is unknown): then run the plain template.
 */
export function buildAgentArgv(target: Target, prompt: string): string[] | null {
  if (target.template !== "opencode" && !target.model && !target.effort && !target.variant) return null;
  const build = builderFor(target);
  if (!build) return null;
  return ["sh", "-c", ENV_SETUP, "agent", ...build(target, prompt)];
}

/** "provider=… template=… model=… effort=… variant=…", only the fields that are set. */
export function describeTarget(t: Target): string {
  const parts = [`provider=${t.provider}`, `template=${t.template}`];
  if (t.model) parts.push(`model=${t.model}`);
  if (t.effort) parts.push(`effort=${t.effort}`);
  if (t.variant) parts.push(`variant=${t.variant}`);
  return parts.join(" ");
}

/**
 * The body of an hc template (its standing instructions), or "" when unreadable.
 * A raw-argv launch skips the template, so the body is prepended to the prompt.
 */
export function templateBody(template: string, dir = join(homedir(), ".config", "herdr-core", "templates")): string {
  try {
    const text = readFileSync(join(dir, `${template}.md`), "utf8");
    const m = /^---\n[\s\S]*?\n---\n?([\s\S]*)$/.exec(text);
    return (m ? m[1]! : text).trim();
  } catch {
    return "";
  }
}

/** Prompt for a raw-argv launch: template body first, then the task. */
export function withTemplateBody(template: string, prompt: string, dir?: string): string {
  const body = templateBody(template, dir);
  return body ? `${body}\n\n${prompt}` : prompt;
}
