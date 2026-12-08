import { execFileSync } from "node:child_process";
import { randomUUID } from "node:crypto";
import {
  existsSync,
  mkdirSync,
  readdirSync,
  readFileSync,
  renameSync,
  writeFileSync,
} from "node:fs";
import { homedir } from "node:os";
import { join, resolve } from "node:path";
import type {
  HandoffThread,
  ProviderKind,
  ProviderSessionState,
  WorktreeInfo,
} from "./types.js";

export function defaultStateDir(): string {
  return (
    process.env.HERDR_HANDOFF_STATE_DIR ??
    join(homedir(), ".local", "state", "herdr-handoff")
  );
}

export function detectWorktreeInfo(cwd: string): WorktreeInfo {
  const absCwd = resolve(cwd);
  try {
    const gitRoot = execFileSync(
      "git",
      ["-C", absCwd, "rev-parse", "--show-toplevel"],
      { encoding: "utf8", stdio: ["ignore", "pipe", "ignore"] },
    ).trim();
    let gitBranch: string | null = null;
    try {
      gitBranch = execFileSync(
        "git",
        ["-C", absCwd, "rev-parse", "--abbrev-ref", "HEAD"],
        { encoding: "utf8", stdio: ["ignore", "pipe", "ignore"] },
      ).trim();
    } catch {
      gitBranch = null;
    }
    return { cwd: absCwd, gitRoot: gitRoot || null, gitBranch };
  } catch {
    return { cwd: absCwd, gitRoot: null, gitBranch: null };
  }
}

function emptySession(provider: ProviderKind): ProviderSessionState {
  return {
    provider,
    nativeSessionId: null,
    nativeLogPath: null,
    hcTerminal: null,
    deliveredUpToOrdinal: 0,
    lastCompletedRunOrdinal: 0,
    updatedAt: null,
  };
}

export class ThreadStore {
  private readonly threadsDir: string;

  constructor(private readonly stateDir: string = defaultStateDir()) {
    this.threadsDir = join(this.stateDir, "threads");
    mkdirSync(this.threadsDir, { recursive: true });
  }

  get rootDir(): string {
    return this.stateDir;
  }

  private threadPath(threadId: string): string {
    if (!/^[a-zA-Z0-9._-]+$/.test(threadId)) {
      throw new Error(`Invalid thread ID: ${threadId}`);
    }
    return join(this.threadsDir, `${threadId}.json`);
  }

  create(params: {
    id?: string;
    cwd: string;
    initialProvider?: ProviderKind;
  }): HandoffThread {
    const id = params.id ?? `thr_${randomUUID().slice(0, 12)}`;
    const filePath = this.threadPath(id);
    if (existsSync(filePath)) {
      throw new Error(`Thread already exists: ${id}`);
    }
    const now = new Date().toISOString();
    const wt = detectWorktreeInfo(params.cwd);
    const thread: HandoffThread = {
      version: 1,
      id,
      cwd: wt.cwd,
      gitRoot: wt.gitRoot,
      gitBranch: wt.gitBranch,
      activeProvider: params.initialProvider ?? "claude",
      createdAt: now,
      updatedAt: now,
      sessions: {
        claude: emptySession("claude"),
        codex: emptySession("codex"),
      },
      runs: [],
      handoffs: [],
    };
    this.save(thread);
    return thread;
  }

  load(threadId: string): HandoffThread {
    const filePath = this.threadPath(threadId);
    if (!existsSync(filePath)) {
      throw new Error(`Thread not found: ${threadId}`);
    }
    const raw = readFileSync(filePath, "utf8");
    return JSON.parse(raw) as HandoffThread;
  }

  exists(threadId: string): boolean {
    return existsSync(this.threadPath(threadId));
  }

  save(thread: HandoffThread): void {
    thread.updatedAt = new Date().toISOString();
    const filePath = this.threadPath(thread.id);
    const tmpPath = `${filePath}.tmp.${process.pid}.${Date.now()}`;
    writeFileSync(tmpPath, JSON.stringify(thread, null, 2) + "\n", "utf8");
    renameSync(tmpPath, filePath);
  }

  list(): HandoffThread[] {
    if (!existsSync(this.threadsDir)) return [];
    const files = readdirSync(this.threadsDir).filter((f) =>
      f.endsWith(".json"),
    );
    return files
      .map((f) => {
        const raw = readFileSync(join(this.threadsDir, f), "utf8");
        return JSON.parse(raw) as HandoffThread;
      })
      .sort((a, b) => b.updatedAt.localeCompare(a.updatedAt));
  }
}
