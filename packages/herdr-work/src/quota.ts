/**
 * Deterministic detectors for terminal screen conditions:
 * 1. LLM/CLI quota or rate-limit exhaustion -> triggers automatic supervisor swap
 * 2. Interactive startup/permission menus -> flags task as waiting on human click & defers prompt injection
 */

const QUOTA_PATTERNS: Array<{ label: string; re: RegExp }> = [
  { label: "claude_weekly_limit", re: /you'?ve hit your (weekly|5-hour|session|usage) limit/i },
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
