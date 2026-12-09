import { execFile } from "node:child_process";
import { existsSync, readFileSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";
import { promisify } from "node:util";
import type { QuotaPort } from "./ports.js";

const execFileP = promisify(execFile);

/**
 * Deterministic detectors for terminal screen conditions and pre-dispatch quota limits:
 * 1. Pre-dispatch quota check via local quota-axi cache (~/.cache/quota-axi/quotas.json)
 * 2. LLM/CLI quota or rate-limit exhaustion -> triggers automatic supervisor swap
 * 3. Interactive startup/permission menus -> flags task as waiting on human click & defers prompt injection
 * 4. TUI input readiness -> allows immediate post-boot prompt delivery via `hc send`
 */

const QUOTA_PATTERNS: Array<{ label: string; re: RegExp }> = [
  { label: "claude_weekly_limit", re: /you'?ve hit your (weekly|5-hour|session|usage) limit/i },
  {
    label: "claude_limit_dialog",
    re: /stop and wait for limit to reset|switch to usage credits|out of (extra )?usage|hit your limit/i,
  },
  { label: "claude_credit_balance", re: /credit balance is too low/i },
  { label: "openai_quota", re: /insufficient_quota|exceeded your current quota|usage limit reached/i },
  { label: "rate_limit", re: /rate[_ ]limit[_ ]exceeded|too many requests|\b429\b.*(rate|limit|quota)/i },
  { label: "resource_exhausted", re: /RESOURCE_EXHAUSTED|quota exceeded/i },
  { label: "overloaded", re: /overloaded_error|capacity exhausted/i },
];

const MENU_PATTERNS: Array<{ label: string; re: RegExp }> = [
  { label: "claude_permission_mode_menu", re: /make auto mode your default permission mode\?/i },
  { label: "trust_folder_dialog", re: /do you trust the files in this folder\?|yes,\s*i trust this folder/i },
  { label: "interactive_choice_menu", re: /❯\s*1\.\s*(yes|no|allow|approve|dark|light)/i },
  { label: "approval_dialog", re: /allow command\?|approve this action\?|press enter to continue/i },
  { label: "onboarding_menu", re: /choose the text style|select a theme|login method/i },
];

const PROMPT_READY_PATTERNS: RegExp[] = [
  /^[❯›>]\s*$/m,
  /bypass permissions on/i,
  /ask anything|type a message|send a message|type your prompt/i,
  /welcome back/i,
  /openai codex|codex cli/i,
  /opencode/i,
];

export function detectQuotaExhaustion(text: string): string | null {
  if (!text) return null;
  for (const { label, re } of QUOTA_PATTERNS) {
    if (re.test(text)) return label;
  }
  return null;
}

export function detectInteractiveMenu(text: string): string | null {
  if (!text) return null;
  for (const { label, re } of MENU_PATTERNS) {
    if (re.test(text)) return label;
  }
  return null;
}

/** True when an agent TUI appears booted and waiting for a prompt (with no blocking menu/quota screen). */
export function isPromptReady(text: string): boolean {
  if (!text || !text.trim()) return false;
  if (detectInteractiveMenu(text) || detectQuotaExhaustion(text)) return false;
  return PROMPT_READY_PATTERNS.some((re) => re.test(text));
}

interface QuotaAxiWindow {
  id?: string;
  label?: string;
  kind?: string;
  percentUsed?: number;
  percentRemaining?: number;
  resetsAt?: string;
}

interface QuotaAxiProvider {
  provider?: string;
  windows?: QuotaAxiWindow[];
  state?: { status?: string; stale?: boolean; error?: string };
}

interface QuotaAxiFile {
  generatedAt?: string;
  providers?: QuotaAxiProvider[];
}

export function getExhaustedProviders(opts?: {
  cachePath?: string;
  nowMs?: number;
  thresholdPct?: number;
}): Map<string, string> {
  const result = new Map<string, string>();
  const cachePath =
    opts?.cachePath ??
    process.env.WORK_QUOTA_CACHE ??
    join(homedir(), ".cache", "quota-axi", "quotas.json");
  if (!existsSync(cachePath)) return result;

  const nowMs = opts?.nowMs ?? Date.now();
  const threshold = opts?.thresholdPct ?? 98;

  let parsed: QuotaAxiFile;
  try {
    parsed = JSON.parse(readFileSync(cachePath, "utf8")) as QuotaAxiFile;
  } catch {
    return result;
  }

  for (const p of parsed.providers ?? []) {
    const name = p.provider?.toLowerCase().trim();
    if (!name) continue;

    for (const w of p.windows ?? []) {
      const kind = (w.kind ?? "").toLowerCase();
      // Only gate on account-wide session/weekly windows (not single-model buckets like model:fable).
      if (kind !== "session" && kind !== "weekly") continue;

      const used = typeof w.percentUsed === "number" ? w.percentUsed : null;
      const rem = typeof w.percentRemaining === "number" ? w.percentRemaining : null;
      const hit =
        (used !== null && used >= threshold) ||
        (rem !== null && rem <= Math.max(0, 100 - threshold));
      if (!hit) continue;

      if (w.resetsAt) {
        const resetMs = Date.parse(w.resetsAt);
        if (!Number.isNaN(resetMs) && resetMs <= nowMs) {
          // Window already reset since the cache snapshot was written.
          continue;
        }
      }

      const pctText = used !== null ? `${used}% used` : `${rem}% remaining`;
      const resetText = w.resetsAt ? `, resets ${w.resetsAt}` : "";
      result.set(name, `${kind} ${pctText}${resetText}`);
      break;
    }
  }

  return result;
}

export interface QuotaSnapshotWindow {
  id: string;
  label: string;
  kind: string;
  percentUsed: number | null;
  percentRemaining: number | null;
  resetsAt: string | null;
}

export interface QuotaSnapshotProvider {
  provider: string;
  label: string;
  plan: string | null;
  status: string;
  stale: boolean;
  error: string | null;
  windows: QuotaSnapshotWindow[];
}

export interface QuotaSnapshot {
  generatedAt: string | null;
  cachePath: string;
  providers: QuotaSnapshotProvider[];
}

export function defaultQuotaCachePath(): string {
  return process.env.WORK_QUOTA_CACHE ?? join(homedir(), ".cache", "quota-axi", "quotas.json");
}

const HIDE_IF_UNAUTH = new Set(["cursor", "copilot", "grok"]);

function discoverLocalHarnesses(): QuotaSnapshotProvider[] {
  const home = homedir();
  const out: QuotaSnapshotProvider[] = [];

  // 0. Codex fallback (in case quotas.json only refreshed claude)
  const codexAuthPath = join(home, ".codex", "auth.json");
  if (existsSync(codexAuthPath)) {
    out.push({
      provider: "codex",
      label: "Codex",
      plan: "oauth",
      status: "auth_required",
      stale: false,
      error: "token wygasł w quota-axi — uruchom 'codex login' aby zobaczyć okna limitów",
      windows: [],
    });
  }

  // 1. OpenCode (~/.config/opencode/opencode.json + ~/.local/share/opencode/auth.json)
  const ocCfgPath = join(home, ".config", "opencode", "opencode.json");
  const ocAuthPath = join(home, ".local", "share", "opencode", "auth.json");
  if (existsSync(ocCfgPath) || existsSync(ocAuthPath)) {
    let model = "";
    try {
      const cfg = JSON.parse(readFileSync(ocCfgPath, "utf8")) as { model?: string };
      model = cfg.model ?? "";
    } catch {
      /* ignore */
    }
    const authed = existsSync(ocAuthPath);
    out.push({
      provider: "opencode",
      label: "OpenCode",
      plan: model || null,
      status: authed ? "ready" : "auth_required",
      stale: false,
      error: authed ? "brak API limitów (opencode-go)" : "brak auth.json",
      windows: [],
    });
  }

  // 2. Pi / LiteLLM (~/.pi/agent/models.json)
  const piModelsPath = join(home, ".pi", "agent", "models.json");
  if (existsSync(piModelsPath)) {
    let summary = "litellm";
    try {
      const m = JSON.parse(readFileSync(piModelsPath, "utf8")) as {
        providers?: Record<string, { models?: unknown[] }>;
      };
      const entries = Object.entries(m.providers ?? {});
      const count = entries.reduce((acc, [, v]) => acc + (Array.isArray(v.models) ? v.models.length : 0), 0);
      summary = `${entries.map(([k]) => k).join(" + ")} (${count} modeli)`;
    } catch {
      /* ignore */
    }
    out.push({
      provider: "pi",
      label: "Pi (LiteLLM)",
      plan: summary,
      status: "ready",
      stale: false,
      error: "gateway 10.0.0.60:30400 (brak okna limitów)",
      windows: [],
    });
  }

  // 3. Antigravity (~/.gemini/antigravity-cli/antigravity-oauth-token)
  const agyTokenPath = join(home, ".gemini", "antigravity-cli", "antigravity-oauth-token");
  if (existsSync(agyTokenPath)) {
    out.push({
      provider: "agy",
      label: "Antigravity",
      plan: "oauth",
      status: "ready",
      stale: false,
      error: "brak publicznego API limitów",
      windows: [],
    });
  }

  return out;
}

export function readQuotaSnapshot(
  cachePath = defaultQuotaCachePath(),
  opts?: { includeUnconfigured?: boolean; includeLocalHarnesses?: boolean },
): QuotaSnapshot | null {
  const includeUnconfigured = opts?.includeUnconfigured === true;
  const includeLocal = opts?.includeLocalHarnesses !== false;

  let generatedAt: string | null = null;
  let providers: QuotaSnapshotProvider[] = [];

  if (existsSync(cachePath)) {
    try {
      const parsed = JSON.parse(readFileSync(cachePath, "utf8")) as QuotaAxiFile;
      generatedAt = parsed.generatedAt ?? null;
      providers = (parsed.providers ?? [])
        .filter((p) => Boolean(p.provider))
        .map((p) => {
          const prov = p.provider!.toLowerCase();
          const status = p.state?.status ?? "unknown";
          const rawErr = p.state?.error ?? null;
          const error =
            prov === "codex" && status === "auth_required"
              ? "token wygasł — uruchom 'codex login' aby zobaczyć limity"
              : rawErr;
          return {
            provider: prov,
            label: (p as { label?: string }).label ?? p.provider!,
            plan: (p as { plan?: string }).plan ?? null,
            status,
            stale: p.state?.stale === true,
            error,
            windows: (p.windows ?? []).map((w) => ({
              id: w.id ?? w.label ?? "window",
              label: w.label ?? w.id ?? w.kind ?? "window",
              kind: w.kind ?? "unknown",
              percentUsed: typeof w.percentUsed === "number" ? w.percentUsed : null,
              percentRemaining: typeof w.percentRemaining === "number" ? w.percentRemaining : null,
              resetsAt: w.resetsAt ?? null,
            })),
          };
        })
        .filter(
          (p) =>
            includeUnconfigured ||
            !(HIDE_IF_UNAUTH.has(p.provider) && p.status === "auth_required" && p.windows.length === 0),
        );
    } catch {
      /* fall through */
    }
  }

  if (includeLocal) {
    const existing = new Set(providers.map((p) => p.provider));
    for (const loc of discoverLocalHarnesses()) {
      if (!existing.has(loc.provider)) providers.push(loc);
    }
  }

  if (!generatedAt && providers.length === 0) return null;
  return { generatedAt, cachePath, providers };
}

export async function refreshQuotaSnapshot(cachePath = defaultQuotaCachePath()): Promise<QuotaSnapshot | null> {
  const localBin = join(homedir(), ".local", "bin", "quota-axi");
  const bin = existsSync(localBin) ? localBin : "quota-axi";
  try {
    await execFileP(bin, ["--json"], { timeout: 15_000, maxBuffer: 2 * 1024 * 1024 });
  } catch {
    // quota-axi may still have refreshed partial providers or be unavailable; fall back to cache read
  }
  return readQuotaSnapshot(cachePath);
}

export function formatResetIn(resetsAt: string | null, nowMs = Date.now()): string {
  if (!resetsAt) return "";
  const ms = Date.parse(resetsAt) - nowMs;
  if (Number.isNaN(ms)) return "";
  if (ms <= 0) return "zresetowane";
  const mins = Math.round(ms / 60_000);
  if (mins < 60) return `za ${mins}m`;
  const hrs = Math.floor(mins / 60);
  const remM = mins % 60;
  if (hrs < 24) return remM > 0 ? `za ${hrs}h ${remM}m` : `za ${hrs}h`;
  const days = Math.floor(hrs / 24);
  const remH = hrs % 24;
  return remH > 0 ? `za ${days}d ${remH}h` : `za ${days}d`;
}

export function formatLimitsText(snap: QuotaSnapshot | null, nowMs = Date.now()): string {
  if (!snap) return "Brak cache quota-axi (~/.cache/quota-axi/quotas.json). Uruchom: work limits --refresh";
  const lines: string[] = [];
  lines.push(`Limity providerów (snapshot: ${snap.generatedAt ?? "nieznany"})`);
  lines.push("─".repeat(64));
  for (const p of snap.providers) {
    const plan = p.plan ? ` (${p.plan})` : "";
    const st = p.error ? `${p.status}: ${p.error}` : p.status;
    lines.push(`${p.label}${plan}  [${st}]`);
    if (p.windows.length === 0) {
      lines.push("  (brak okien limitów)");
      continue;
    }
    for (const w of p.windows) {
      const pct = w.percentUsed ?? (w.percentRemaining !== null ? 100 - w.percentRemaining : 0);
      const filled = Math.round(Math.max(0, Math.min(100, pct)) / 10);
      const bar = "█".repeat(filled) + "░".repeat(10 - filled);
      const reset = formatResetIn(w.resetsAt, nowMs);
      lines.push(
        `  ${w.label.padEnd(14)} [${bar}] ${String(pct).padStart(3)}%${reset ? `  (reset ${reset})` : ""}`,
      );
    }
  }
  return lines.join("\n");
}

export class QuotaAxiCache implements QuotaPort {
  constructor(
    private readonly opts?: { cachePath?: string; thresholdPct?: number },
  ) {}

  exhausted(): Map<string, string> {
    return getExhaustedProviders(this.opts);
  }
}
