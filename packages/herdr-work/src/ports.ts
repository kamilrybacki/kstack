/** Ports (interfaces) the CLI depends on. Real adapters talk to Splicedock and hc; tests use fakes. */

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
  /** Agent kind reported by hc (claude-code, codex, ...), or null for plain programs. */
  agent: string | null;
  cwd: string | null;
  /** Address of the terminal that started this one, or null. */
  parent: string | null;
}

/** The Orchestrator space in the herdr-app doc. New agents are never placed here. */
export const ORCH_SPACE_ID = "sp0000000000000000000000000000orch";

/** A space as stored in the herdr-app doc. */
export interface AppSpace {
  id: string;
  name: string;
  folder: string;
  tabs: Array<{
    id: string;
    name: string;
    root: {
      id: string;
      type: string;
      children: Array<{ id: string; type: string; content: { terminal: string } }>;
    };
  }>;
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
  /**
   * Send text to a terminal. `ifStatus` makes hc refuse unless the terminal has that status.
   * Never forces: a blocked terminal is refused by hc.
   */
  send(address: string, text: string, opts?: { ifStatus?: "idle" | "working" }): Promise<void>;
  tail(address: string, lines: number): Promise<string>;
  kill(address: string): Promise<void>;
  rm?(address: string): Promise<void>;
  /** Spaces from the herdr-app doc. */
  appSpaces(): Promise<AppSpace[]>;
  /**
   * Pin a terminal as a tab in the space `spaceId` (herdr-app doc + labels). Returns the `where` label.
   * The orchestrator space is refused unless `allowOrchestrator` (only `work handoff` sets it).
   */
  attachToSpace(a: { address: string; spaceId: string; tabName: string; allowOrchestrator?: boolean }): Promise<string>;
}
