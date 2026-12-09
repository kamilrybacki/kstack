import { existsSync, readFileSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";
import type { BeadsPort, HandoffPort, Issue, Route, RouterPort, Target } from "./ports.js";
import { type KstackConfigSource, requireKstackValue } from "./kstack-config.js";

/**
 * Splicedock MCP endpoint. WORK_SPLICEDOCK_URL (full URL) wins; otherwise
 * KSTACK_SPLICEDOCK_URL (base URL, no query) plus `?profile=workspace`.
 */
export function resolveSplicedockUrl(src: KstackConfigSource = {}): string {
  const override = (src.env ?? process.env).WORK_SPLICEDOCK_URL?.trim();
  if (override) return override;
  return `${requireKstackValue("KSTACK_SPLICEDOCK_URL", src)}?profile=workspace`;
}

export function resolveToken(): string {
  if (process.env.SPLICEDOCK_MCP_TOKEN?.trim()) return process.env.SPLICEDOCK_MCP_TOKEN.trim();
  const base = process.env.XDG_CONFIG_HOME || join(homedir(), ".config");
  const file = join(base, "splicedock", "token");
  if (existsSync(file)) {
    const v = readFileSync(file, "utf8").trim();
    if (v) return v;
  }
  throw new Error("No Splicedock token (set SPLICEDOCK_MCP_TOKEN or write ~/.config/splicedock/token)");
}

/** Minimal MCP-over-HTTP tool caller for Splicedock. */
export class SplicedockClient {
  constructor(
    private readonly url: string = resolveSplicedockUrl(),
    private readonly token: string = resolveToken(),
    private readonly timeoutMs = 30_000,
  ) {}

  async call(name: string, args: Record<string, unknown>): Promise<unknown> {
    const ctl = new AbortController();
    const timer = setTimeout(() => ctl.abort(), this.timeoutMs);
    try {
      const res = await fetch(this.url, {
        method: "POST",
        headers: {
          Authorization: `Bearer ${this.token}`,
          "Content-Type": "application/json",
          Accept: "application/json, text/event-stream",
        },
        body: JSON.stringify({
          jsonrpc: "2.0",
          id: 1,
          method: "tools/call",
          params: { name, arguments: args },
        }),
        signal: ctl.signal,
      });
      let raw = (await res.text()).trim();
      if (!res.ok) throw new Error(`Splicedock HTTP ${res.status}: ${raw.slice(0, 200)}`);
      const sse = raw.split(/\r?\n/).find((l) => l.startsWith("data: "));
      if (sse) raw = sse.slice(6).trim();
      const env = JSON.parse(raw) as {
        error?: { message?: string };
        result?: { isError?: boolean; content?: Array<{ text?: string }> };
      };
      if (env.error) throw new Error(`${name}: ${env.error.message ?? "RPC error"}`);
      const text = env.result?.content?.[0]?.text ?? "";
      if (env.result?.isError) throw new Error(`${name}: ${text}`);
      try {
        return JSON.parse(text);
      } catch {
        return text;
      }
    } finally {
      clearTimeout(timer);
    }
  }
}

function asArray(v: unknown): Issue[] {
  return Array.isArray(v) ? (v as Issue[]) : [];
}

export class SplicedockBeads implements BeadsPort {
  constructor(private readonly sd: SplicedockClient) {}

  async create(a: { title: string; description: string; priority?: number; labels: string[] }) {
    const r = (await this.sd.call("beads__create", { ...a, issue_type: "task" })) as { id?: string };
    if (!r?.id) throw new Error(`beads__create returned no id: ${JSON.stringify(r)}`);
    return r.id;
  }
  async ready(a: { labels: string[]; limit: number }) {
    return asArray(await this.sd.call("beads__ready", { ...a, unassigned: true }));
  }
  async list(a: { labels: string[]; status?: string }) {
    const args: Record<string, unknown> = { labels: a.labels, limit: 100 };
    if (a.status) args.status = a.status;
    return asArray(await this.sd.call("beads__list", args));
  }
  async show(id: string) {
    return (await this.sd.call("beads__show", { issue_id: id })) as Issue;
  }
  async claim(id: string) {
    await this.sd.call("beads__claim", { issue_id: id });
  }
  async update(id: string, patch: { status?: string }) {
    await this.sd.call("beads__update", { issue_id: id, ...patch });
  }
  async note(id: string, text: string) {
    await this.sd.call("beads__note", { issue_id: id, text });
  }
  async close(id: string, reason: string) {
    await this.sd.call("beads__close", { issue_id: id, reason });
  }
}

interface RawTarget {
  provider?: string;
  template?: string;
  model?: string;
  effort?: string;
  variant?: string;
}

function toTarget(t: RawTarget | undefined, defaultEffort?: string): Target | undefined {
  if (!t?.provider) return undefined;
  const effort = t.effort ?? (t.variant ? undefined : defaultEffort);
  return {
    provider: t.provider,
    template: t.template ?? t.provider,
    ...(t.model ? { model: t.model } : {}),
    ...(effort ? { effort } : {}),
    ...(t.variant ? { variant: t.variant } : {}),
  };
}

export class UseJevRouter implements RouterPort {
  constructor(private readonly sd: SplicedockClient) {}

  async route(a: { task: string; files?: string[]; currentHost: string }): Promise<Route> {
    const r = (await this.sd.call("use_jev__route_task", {
      task: a.task,
      ...(a.files ? { files: a.files } : {}),
      current_host: a.currentHost,
    })) as {
      role?: string;
      effort?: string;
      tier?: number;
      sensitivity?: string;
      target?: RawTarget;
      fallback?: RawTarget;
      review?: RawTarget;
      escalate?: RawTarget;
      host?: string;
      host_routing?: { remote?: boolean };
    };
    const sensitivity = r.sensitivity ?? "standard";
    const isRestricted = sensitivity === "restricted";
    const defaultTarget: Target = { provider: "codex", template: "codex", ...(r.effort ? { effort: r.effort } : {}) };
    const defaultFallback: Target = isRestricted
      ? { provider: "claude", template: "claude" }
      : { provider: "opencode", template: "opencode" };
    const defaultEscalate: Target = { provider: "claude", template: "claude" };

    // use-jev may put the target's effort only at the top level.
    const target = toTarget(r.target, r.effort) ?? toTarget(r.fallback) ?? toTarget(r.escalate) ?? defaultTarget;
    const fallback =
      toTarget(r.fallback) ??
      (target.provider !== defaultFallback.provider ? defaultFallback : defaultEscalate);
    const escalate =
      toTarget(r.escalate) ??
      (target.provider !== defaultEscalate.provider && fallback.provider !== defaultEscalate.provider
        ? defaultEscalate
        : undefined);

    return {
      role: r.role,
      tier: r.tier,
      sensitivity,
      target,
      fallback,
      review: toTarget(r.review),
      escalate,
      host: r.host,
      remote: r.host_routing?.remote === true,
    };
  }
}

export class SplicedockHandoff implements HandoffPort {
  constructor(private readonly sd: SplicedockClient) {}

  async initThread(a: {
    threadId: string;
    cwd: string;
    provider: string;
    parentTerminal?: string;
  }): Promise<void> {
    await this.sd.call("herdr_handoff__handoff_init_thread", {
      threadId: a.threadId,
      cwd: a.cwd,
      provider: a.provider,
      ...(a.parentTerminal ? { parentTerminal: a.parentTerminal } : {}),
    });
  }

  async getPromptContext(a: {
    threadId: string;
    cwd: string;
    provider: string;
  }): Promise<string | null> {
    const res = (await this.sd.call("herdr_handoff__handoff_get_prompt_context", {
      threadId: a.threadId,
      cwd: a.cwd,
      provider: a.provider,
    })) as { injected?: boolean; additionalContext?: string | null };
    return res?.injected && res.additionalContext ? res.additionalContext : null;
  }
}
