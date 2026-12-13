import { execFile } from "node:child_process";
import { existsSync, mkdirSync, readdirSync, readFileSync, statSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";
import { dirname, join } from "node:path";
import { promisify } from "node:util";

const execFileP = promisify(execFile);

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

/**
 * Reads the latest live `rate_limits` event emitted by Codex CLI into `~/.codex/sessions/<Y>/<M>/<D>/*.jsonl`.
 * Works even when `quota-axi`'s OAuth cache for Codex is expired, because Codex writes real 5h/weekly
 * rate_limits on every turn.
 */
export function readCodexSessionQuota(
  sessionsRoot = process.env.WORK_CODEX_SESSIONS ?? join(homedir(), ".codex", "sessions"),
): QuotaSnapshotProvider | null {
  if (!existsSync(sessionsRoot)) return null;

  // Walk up to 4 levels (<year>/<month>/<day>/*.jsonl) and sort newest mtime first
  const files: Array<{ path: string; mtimeMs: number }> = [];
  const walk = (dir: string, depth: number) => {
    if (depth > 4) return;
    let entries;
    try {
      entries = readdirSync(dir, { withFileTypes: true });
    } catch {
      return;
    }
    for (const e of entries) {
      const full = join(dir, e.name);
      if (e.isDirectory()) {
        walk(full, depth + 1);
      } else if (e.isFile() && e.name.endsWith(".jsonl")) {
        try {
          files.push({ path: full, mtimeMs: statSync(full).mtimeMs });
        } catch {
          /* ignore */
        }
      }
    }
  };
  walk(sessionsRoot, 0);
  files.sort((a, b) => b.mtimeMs - a.mtimeMs);

  interface CodexRateBucket {
    used_percent?: number;
    window_minutes?: number;
    resets_at?: number;
  }
  interface CodexRateLimits {
    primary?: CodexRateBucket | null;
    secondary?: CodexRateBucket | null;
    plan_type?: string | null;
  }

  for (const f of files.slice(0, 8)) {
    let raw: string;
    try {
      raw = readFileSync(f.path, "utf8");
    } catch {
      continue;
    }
    if (!raw.includes('"rate_limits"')) continue;
    const lines = raw.split("\n");
    for (let i = lines.length - 1; i >= 0; i--) {
      const line = lines[i]!;
      if (!line.includes('"rate_limits"')) continue;
      try {
        const evt = JSON.parse(line) as {
          timestamp?: string;
          payload?: { rate_limits?: CodexRateLimits | null };
        };
        const rl = evt.payload?.rate_limits;
        if (!rl || (!rl.primary && !rl.secondary)) continue;

        const windows: QuotaSnapshotWindow[] = [];
        const addBucket = (id: string, b: CodexRateBucket | null | undefined) => {
          if (!b || typeof b.used_percent !== "number") return;
          const mins = b.window_minutes ?? (id === "primary" ? 300 : 10080);
          const isWeekly = mins >= 1440;
          const kind = isWeekly ? "weekly" : "session";
          const label = isWeekly ? "week" : mins === 300 ? "session (5h)" : `${mins}m`;
          const resetsAt =
            typeof b.resets_at === "number" ? new Date(b.resets_at * 1000).toISOString() : null;
          windows.push({
            id,
            label,
            kind,
            percentUsed: Math.round(b.used_percent),
            percentRemaining: Math.max(0, 100 - Math.round(b.used_percent)),
            resetsAt,
          });
        };
        addBucket("primary", rl.primary);
        addBucket("secondary", rl.secondary);
        if (windows.length === 0) continue;

        return {
          provider: "codex",
          label: "Codex",
          plan: rl.plan_type ?? "oauth",
          status: "fresh",
          stale: false,
          error: null,
          windows,
        };
      } catch {
        /* ignore malformed line */
      }
    }
  }
  return null;
}

function agyQuotaCachePath(): string {
  const base = process.env.WORK_STATE_DIR ?? join(homedir(), ".local", "state", "herdr-work");
  return join(base, "agy-quota.json");
}

function resolveAgyBin(): string | null {
  if (process.env.WORK_AGY_BIN && existsSync(process.env.WORK_AGY_BIN)) {
    return process.env.WORK_AGY_BIN;
  }
  const candidates = [
    join(homedir(), ".local", "bin", "agy"),
    "/usr/local/bin/agy",
  ];
  for (const c of candidates) {
    if (existsSync(c)) return c;
  }
  try {
    for (const entry of readdirSync("/tmp")) {
      if (!entry.startsWith("neon-")) continue;
      const p = join("/tmp", entry, "bin", "agy");
      if (existsSync(p)) return p;
    }
  } catch {
    /* ignore */
  }
  return null;
}

interface AgyUsageJson {
  status?: string;
  command?: {
    data?: {
      groups?: Array<{
        name?: string;
        buckets?: Array<{
          id?: string;
          name?: string;
          window?: string;
          remaining_fraction?: number;
          reset_time?: string;
        }>;
      }>;
    };
  };
}

export function parseAgyUsageJson(raw: string): QuotaSnapshotProvider | null {
  try {
    const parsed = JSON.parse(raw) as AgyUsageJson;
    const groups = parsed.command?.data?.groups;
    if (!Array.isArray(groups) || groups.length === 0) return null;

    const windows: QuotaSnapshotWindow[] = [];
    for (const g of groups) {
      const gPrefix = (g.name ?? "")
        .replace(/Models?/i, "")
        .replace(/Claude and GPT/i, "Claude/GPT")
        .trim();
      for (const b of g.buckets ?? []) {
        if (typeof b.remaining_fraction !== "number") continue;
        const rem = Math.max(0, Math.min(100, Math.round(b.remaining_fraction * 100)));
        const used = 100 - rem;
        const win = (b.window ?? "").toLowerCase();
        const kind = win === "weekly" ? "weekly" : win === "5h" ? "session" : win || "unknown";
        const label = `${gPrefix} ${win === "weekly" ? "week" : win || b.id}`.trim();
        windows.push({
          id: b.id ?? label,
          label,
          kind,
          percentUsed: used,
          percentRemaining: rem,
          resetsAt: b.reset_time ?? null,
        });
      }
    }
    if (windows.length === 0) return null;

    return {
      provider: "agy",
      label: "Antigravity",
      plan: "oauth",
      status: "fresh",
      stale: false,
      error: null,
      windows,
    };
  } catch {
    return null;
  }
}

export function readAgyQuotaCache(cachePath = agyQuotaCachePath()): QuotaSnapshotProvider | null {
  if (!existsSync(cachePath)) return null;
  try {
    return parseAgyUsageJson(readFileSync(cachePath, "utf8"));
  } catch {
    return null;
  }
}

export async function refreshAgyQuota(cachePath = agyQuotaCachePath()): Promise<QuotaSnapshotProvider | null> {
  const bin = resolveAgyBin();
  if (!bin) return readAgyQuotaCache(cachePath);
  try {
    const { stdout } = await execFileP(bin, ["usage", "--json"], {
      timeout: 15_000,
      maxBuffer: 2 * 1024 * 1024,
    });
    const parsed = parseAgyUsageJson(stdout);
    if (parsed) {
      mkdirSync(dirname(cachePath), { recursive: true });
      writeFileSync(cachePath, stdout, "utf8");
      return parsed;
    }
  } catch {
    /* ignore */
  }
  return readAgyQuotaCache(cachePath);
}

function openCodeQuotaCachePath(): string {
  const base = process.env.WORK_STATE_DIR ?? join(homedir(), ".local", "state", "herdr-work");
  return join(base, "opencode-quota.json");
}

interface OpenCodeUsageWindow {
  percent?: number;
  resetsAt?: string;
  status?: string;
}

interface OpenCodeUsageResponse {
  usage?: {
    rolling?: OpenCodeUsageWindow;
    weekly?: OpenCodeUsageWindow;
    monthly?: OpenCodeUsageWindow;
  };
}

export function parseOpenCodeUsageJson(raw: string, model: string | null = null): QuotaSnapshotProvider | null {
  try {
    const parsed = JSON.parse(raw) as OpenCodeUsageResponse;
    const u = parsed.usage;
    if (!u) return null;
    const windows: QuotaSnapshotWindow[] = [];
    const add = (id: string, label: string, kind: string, w?: OpenCodeUsageWindow) => {
      if (!w || typeof w.percent !== "number") return;
      const pct = Math.max(0, Math.min(100, Math.round(w.percent)));
      windows.push({
        id,
        label,
        kind,
        percentUsed: pct,
        percentRemaining: 100 - pct,
        resetsAt: w.resetsAt ?? null,
      });
    };
    add("go_rolling", "Go · 5h", "session", u.rolling);
    add("go_weekly", "Go · week", "weekly", u.weekly);
    add("go_monthly", "Go · month", "monthly", u.monthly);
    if (windows.length === 0) return null;
    return {
      provider: "opencode",
      label: "OpenCode",
      plan: model ?? "opencode-go",
      status: "fresh",
      stale: false,
      error: null,
      windows,
    };
  } catch {
    return null;
  }
}

function readOpenCodeModelName(): string | null {
  try {
    const cfg = JSON.parse(
      readFileSync(join(homedir(), ".config", "opencode", "opencode.json"), "utf8"),
    ) as { model?: string };
    return cfg.model ?? null;
  } catch {
    return null;
  }
}

function readOpenCodeGoKey(): string | null {
  if (process.env.OPENCODE_API_KEY?.trim()) return process.env.OPENCODE_API_KEY.trim();
  const authPath = join(homedir(), ".local", "share", "opencode", "auth.json");
  if (!existsSync(authPath)) return null;
  try {
    const auth = JSON.parse(readFileSync(authPath, "utf8")) as {
      "opencode-go"?: { type?: string; key?: string };
    };
    return auth["opencode-go"]?.key?.trim() || null;
  } catch {
    return null;
  }
}

export function readOpenCodeQuotaCache(
  cachePath = openCodeQuotaCachePath(),
): QuotaSnapshotProvider | null {
  if (!existsSync(cachePath)) return null;
  try {
    return parseOpenCodeUsageJson(readFileSync(cachePath, "utf8"), readOpenCodeModelName());
  } catch {
    return null;
  }
}

export async function refreshOpenCodeQuota(
  cachePath = openCodeQuotaCachePath(),
): Promise<QuotaSnapshotProvider | null> {
  const key = readOpenCodeGoKey();
  if (!key) return readOpenCodeQuotaCache(cachePath);
  try {
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), 10_000);
    const res = await fetch("https://opencode.ai/zen/go/v1/usage", {
      headers: { Authorization: `Bearer ${key}`, Accept: "application/json" },
      signal: ctrl.signal,
    }).finally(() => clearTimeout(timer));
    if (res.ok) {
      const text = await res.text();
      const parsed = parseOpenCodeUsageJson(text, readOpenCodeModelName());
      if (parsed) {
        mkdirSync(dirname(cachePath), { recursive: true });
        writeFileSync(cachePath, text, "utf8");
        return parsed;
      }
    }
  } catch {
    /* ignore */
  }
  return readOpenCodeQuotaCache(cachePath);
}

function litellmQuotaCachePath(): string {
  const base = process.env.WORK_STATE_DIR ?? join(homedir(), ".local", "state", "herdr-work");
  return join(base, "litellm-quota.json");
}

interface LiteLlmBucketCache {
  id: string;
  label: string;
  spend: number;
  maxBudget: number | null;
  resetsAt: string | null;
}

export function readLiteLlmQuotaCache(
  cachePath = litellmQuotaCachePath(),
): QuotaSnapshotProvider | null {
  if (!existsSync(cachePath)) return null;
  try {
    const parsed = JSON.parse(readFileSync(cachePath, "utf8")) as {
      summary?: string;
      buckets?: LiteLlmBucketCache[];
    };
    const buckets = parsed.buckets ?? [];
    if (buckets.length === 0) return null;
    const windows: QuotaSnapshotWindow[] = buckets.map((b) => {
      const pct =
        b.maxBudget && b.maxBudget > 0
          ? Math.max(0, Math.min(100, Math.round((b.spend / b.maxBudget) * 100)))
          : 0;
      const budgetTag = b.maxBudget !== null ? `$${b.spend.toFixed(2)}/$${b.maxBudget}` : `$${b.spend.toFixed(2)}`;
      return {
        id: b.id,
        label: `${b.label} ${budgetTag}`,
        kind: "monthly",
        percentUsed: pct,
        percentRemaining: 100 - pct,
        resetsAt: b.resetsAt,
      };
    });
    return {
      provider: "pi",
      label: "Pi (LiteLLM)",
      plan: parsed.summary ?? "litellm",
      status: "fresh",
      stale: false,
      error: null,
      windows,
    };
  } catch {
    return null;
  }
}

export async function refreshLiteLlmQuota(
  cachePath = litellmQuotaCachePath(),
): Promise<QuotaSnapshotProvider | null> {
  const home = homedir();
  const piModelsPath = join(home, ".pi", "agent", "models.json");
  if (!existsSync(piModelsPath)) return null;
  try {
    const m = JSON.parse(readFileSync(piModelsPath, "utf8")) as {
      providers?: Record<string, { baseUrl?: string; apiKey?: string; models?: unknown[] }>;
    };
    const entries = Object.entries(m.providers ?? {});
    const count = entries.reduce((acc, [, v]) => acc + (Array.isArray(v.models) ? v.models.length : 0), 0);
    const summary = `${entries.map(([k]) => k).join(" + ")} (${count} modeli)`;

    const buckets: LiteLlmBucketCache[] = [];
    for (const [name, cfg] of entries) {
      if (!cfg.baseUrl || !cfg.apiKey) continue;
      let key = cfg.apiKey.trim();
      if (key.startsWith("!cat ")) {
        const p = key.slice(5).trim().replace(/^~/, home).replace(/\$HOME/g, home);
        if (!existsSync(p)) continue;
        key = readFileSync(p, "utf8").trim();
      }
      if (!key) continue;
      const origin = new URL(cfg.baseUrl).origin;
      const ctrl = new AbortController();
      const timer = setTimeout(() => ctrl.abort(), 5_000);
      try {
        const res = await fetch(`${origin}/key/info`, {
          headers: { Authorization: `Bearer ${key}` },
          signal: ctrl.signal,
        });
        if (!res.ok) continue;
        const j = (await res.json()) as {
          info?: { spend?: number; max_budget?: number | null; budget_reset_at?: string | null };
        };
        const info = j.info;
        if (!info) continue;
        buckets.push({
          id: name,
          label: name === "litellm" ? "ds" : name.replace(/^litellm-/, ""),
          spend: typeof info.spend === "number" ? info.spend : 0,
          maxBudget: typeof info.max_budget === "number" ? info.max_budget : null,
          resetsAt: info.budget_reset_at ?? null,
        });
      } catch {
        /* ignore */
      } finally {
        clearTimeout(timer);
      }
    }

    if (buckets.length > 0) {
      mkdirSync(dirname(cachePath), { recursive: true });
      writeFileSync(cachePath, JSON.stringify({ summary, buckets }, null, 2), "utf8");
      return readLiteLlmQuotaCache(cachePath);
    }
  } catch {
    /* ignore */
  }
  return readLiteLlmQuotaCache(cachePath);
}

const HIDE_IF_UNAUTH = new Set(["cursor", "copilot", "grok"]);

function discoverLocalHarnesses(): QuotaSnapshotProvider[] {
  const home = homedir();
  const out: QuotaSnapshotProvider[] = [];

  // 0. Codex live session rate_limits (fallback if quota-axi didn't return fresh Codex windows)
  const codexLive = readCodexSessionQuota();
  if (codexLive) {
    out.push(codexLive);
  } else if (existsSync(join(home, ".codex", "auth.json"))) {
    out.push({
      provider: "codex",
      label: "Codex",
      plan: "oauth",
      status: "auth_required",
      stale: false,
      error: "uruchom 'codex login' lub wykonaj 1 turę w Codex aby zobaczyć okna limitów",
      windows: [],
    });
  }

  // 1. OpenCode (`https://opencode.ai/zen/go/v1/usage` cache, or configured fallback)
  const ocLive = readOpenCodeQuotaCache();
  if (ocLive) {
    out.push(ocLive);
  } else {
    const ocCfgPath = join(home, ".config", "opencode", "opencode.json");
    const ocAuthPath = join(home, ".local", "share", "opencode", "auth.json");
    if (existsSync(ocCfgPath) || existsSync(ocAuthPath)) {
      const model = readOpenCodeModelName();
      const authed = existsSync(ocAuthPath);
      out.push({
        provider: "opencode",
        label: "OpenCode",
        plan: model,
        status: authed ? "ready" : "auth_required",
        stale: false,
        error: authed ? "naciśnij 'r' aby pobrać z opencode.ai" : "brak auth.json",
        windows: [],
      });
    }
  }

  // 2. Pi / LiteLLM (live /key/info budget cache, or config check fallback)
  const piLive = readLiteLlmQuotaCache();
  if (piLive) {
    out.push(piLive);
  } else {
    const piModelsPath = join(home, ".pi", "agent", "models.json");
    if (existsSync(piModelsPath)) {
      let summary = "litellm";
      let keyMissingPath: string | null = null;
      try {
        const m = JSON.parse(readFileSync(piModelsPath, "utf8")) as {
          providers?: Record<string, { apiKey?: string; models?: unknown[] }>;
        };
        const entries = Object.entries(m.providers ?? {});
        const count = entries.reduce((acc, [, v]) => acc + (Array.isArray(v.models) ? v.models.length : 0), 0);
        summary = `${entries.map(([k]) => k).join(" + ")} (${count} modeli)`;
        const firstKey = m.providers?.litellm?.apiKey ?? "";
        if (firstKey.startsWith("!cat ")) {
          const p = firstKey.slice(5).trim().replace(/^~/, home).replace(/\$HOME/g, home);
          if (!existsSync(p)) keyMissingPath = p;
        }
      } catch {
        /* ignore */
      }
      out.push({
        provider: "pi",
        label: "Pi (LiteLLM)",
        plan: summary,
        status: keyMissingPath ? "auth_required" : "ready",
        stale: false,
        error: keyMissingPath
          ? `brak pliku klucza na tym hoście (${keyMissingPath})`
          : "naciśnij 'r' aby pobrać budżet z LiteLLM",
        windows: [],
      });
    }
  }

  // 3. Antigravity (`agy usage --json` cache, or oauth ready fallback)
  const agyLive = readAgyQuotaCache();
  if (agyLive) {
    out.push(agyLive);
  } else if (existsSync(join(home, ".gemini", "antigravity-cli", "antigravity-oauth-token"))) {
    out.push({
      provider: "agy",
      label: "Antigravity",
      plan: "oauth",
      status: "ready",
      stale: false,
      error: "naciśnij 'r' aby pobrać przez agy usage",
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
    for (const loc of discoverLocalHarnesses()) {
      const idx = providers.findIndex((p) => p.provider === loc.provider);
      if (idx === -1) {
        providers.push(loc);
      } else if (
        providers[idx]!.windows.length === 0 &&
        loc.windows.length > 0
      ) {
        // Upgrade e.g. Codex auth_required from quota-axi with live session rate_limits!
        providers[idx] = loc;
      }
    }
  }

  if (!generatedAt && providers.length === 0) return null;
  return { generatedAt, cachePath, providers };
}

export async function refreshQuotaSnapshot(cachePath = defaultQuotaCachePath()): Promise<QuotaSnapshot | null> {
  const localBin = join(homedir(), ".local", "bin", "quota-axi");
  const bin = existsSync(localBin) ? localBin : "quota-axi";
  await Promise.all([
    execFileP(bin, ["--json"], { timeout: 15_000, maxBuffer: 2 * 1024 * 1024 }).catch(() => {}),
    refreshAgyQuota().catch(() => {}),
    refreshOpenCodeQuota().catch(() => {}),
    refreshLiteLlmQuota().catch(() => {}),
  ]);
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
      const rem =
        w.percentRemaining ?? (w.percentUsed !== null ? Math.max(0, 100 - w.percentUsed) : 100);
      const clamped = Math.max(0, Math.min(100, rem));
      const filled = Math.round(clamped / 10);
      const bar = "█".repeat(filled) + "░".repeat(10 - filled);
      const reset = formatResetIn(w.resetsAt, nowMs);
      lines.push(
        `  ${w.label.padEnd(16)} [${bar}] ${String(clamped).padStart(3)}% wolne${reset ? `  (reset ${reset})` : ""}`,
      );
    }
  }
  return lines.join("\n");
}
