import { existsSync, readFileSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";
import type { QuotaPort } from "./ports.js";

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

export class QuotaAxiCache implements QuotaPort {
  constructor(
    private readonly opts?: { cachePath?: string; thresholdPct?: number },
  ) {}

  exhausted(): Map<string, string> {
    return getExhaustedProviders(this.opts);
  }
}
