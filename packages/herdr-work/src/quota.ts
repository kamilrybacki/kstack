/**
 * Deterministic detector for LLM/CLI quota or rate-limit exhaustion in terminal output.
 * Covers Claude Code, Codex CLI / OpenAI, OpenCode, Gemini / Antigravity, and generic 429s.
 */
const QUOTA_PATTERNS: Array<{ label: string; re: RegExp }> = [
  { label: "claude_weekly_limit", re: /you'?ve hit your (weekly|5-hour|session|usage) limit/i },
  { label: "claude_credit_balance", re: /credit balance is too low/i },
  { label: "openai_quota", re: /insufficient_quota|exceeded your current quota|usage limit reached/i },
  { label: "rate_limit", re: /rate[_ ]limit[_ ]exceeded|too many requests|\b429\b.*(rate|limit|quota)/i },
  { label: "resource_exhausted", re: /RESOURCE_EXHAUSTED|quota exceeded/i },
  { label: "overloaded", re: /overloaded_error|capacity exhausted/i },
];

export function detectQuotaExhaustion(text: string): string | null {
  if (!text) return null;
  for (const { label, re } of QUOTA_PATTERNS) {
    if (re.test(text)) return label;
  }
  return null;
}
