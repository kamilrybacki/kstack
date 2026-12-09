/** Ports (interfaces) the orchestrator depends on. Real adapters talk to Splicedock and hc; tests use fakes. */

export interface Issue {
  id: string;
  title: string;
  status: string;
  description?: string | null;
  notes?: string | null;
  labels?: string[];
}

export interface BeadsPort {
  create(a: {
    title: string;
    description: string;
    priority?: number;
    labels: string[];
  }): Promise<string>;
  ready(a: { labels: string[]; limit: number }): Promise<Issue[]>;
  list(a: { labels: string[]; status?: string }): Promise<Issue[]>;
  show(id: string): Promise<Issue>;
  /** Atomic claim (CAS). Throws when somebody else already holds the task. */
  claim(id: string): Promise<void>;
  update(id: string, patch: { status?: string }): Promise<void>;
  note(id: string, text: string): Promise<void>;
  close(id: string, reason: string): Promise<void>;
}

export interface Target {
  provider: string;
  template: string;
  model?: string;
  /** Reasoning effort (claude --effort, codex model_reasoning_effort, pi --thinking). */
  effort?: string;
  /** Model variant (opencode); used as effort when no effort is set. */
  variant?: string;
}

export interface Route {
  role?: string;
  tier?: number;
  sensitivity?: string;
  target: Target;
  fallback?: Target;
  review?: Target;
  escalate?: Target;
  host?: string;
  remote?: boolean;
}

export interface RouterPort {
  route(a: { task: string; files?: string[]; currentHost: string }): Promise<Route>;
}

export interface TermInfo {
  address: string;
  name: string | null;
  /** "live" or "finished" */
  state: string;
  /** Program-reported status: idle | working | done | blocked | error, or null. */
  status: string | null;
  turn: number;
  exitCode: number | null;
}

export interface HcPort {
  /** Every terminal, finished ones included. */
  list(): Promise<TermInfo[]>;
  get(address: string): Promise<TermInfo>;
  run(a: {
    template: string;
    prompt: string;
    name: string;
    cwd: string;
    labels: Record<string, string>;
    parent?: string;
    /** Raw agent argv run after `--` instead of the template (routed model/effort). */
    argv?: string[];
    /** Keep running when the parent terminal ends (default true). */
    outliveParent?: boolean;
  }): Promise<{ address: string; firstMessageSent?: boolean }>;
  send(address: string, text: string): Promise<void>;
  tail(address: string, lines: number): Promise<string>;
  kill(address: string): Promise<void>;
  rm?(address: string): Promise<void>;
  /** Pin a terminal as a tab in its matching project space (or Orchestrator fallback) in herdr-app doc. */
  attachToSpace?(a: { address: string; cwd: string; tabName: string }): Promise<string | null>;
  /** Remove a terminal's tab from herdr-app doc on cleanup/cancel. */
  detachFromSpace?(address: string): Promise<void>;
}

export interface HandoffPort {
  initThread(a: {
    threadId: string;
    cwd: string;
    provider: string;
    parentTerminal?: string;
  }): Promise<void>;
  getPromptContext(a: {
    threadId: string;
    cwd: string;
    provider: string;
  }): Promise<string | null>;
}

export interface QuotaPort {
  /** Map of exhausted provider name (lowercase) -> human-readable reason. */
  exhausted(): Promise<Map<string, string>> | Map<string, string>;
}

export interface OrchestratorConfig {
  maxParallel: number;
  /** Total attempts per task, counting the first one. */
  maxAttempts: number;
  currentHost: string;
  /** hc terminal that receives the children's completion notes (the one you type tasks into). */
  parentTerminal?: string;
  /** Max ms to wait right after hc run when first_message wasn't sent yet (0 disables in fast tests). */
  promptReadyWaitMs?: number;
  /** hc template directory (raw-argv launches prepend the template body). Default ~/.config/herdr-core/templates. */
  templateDir?: string;
}
