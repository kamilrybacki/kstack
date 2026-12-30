import { spawn } from "node:child_process";
import { planCliLaunch } from "../cli-launch.js";
import { randomUUID } from "node:crypto";
import { existsSync, readFileSync } from "node:fs";
import { homedir } from "node:os";
import { join, resolve } from "node:path";
import { createInterface } from "node:readline";
import type {
  AdapterTurnRequest,
  AdapterTurnResult,
  DeliveryProbeResult,
  ProviderAdapter,
  StructuredItem,
  ThreadRun,
} from "../types.js";

export function encodeClaudeProjectDir(cwd: string): string {
  // Claude Code encodes /home/user/proj -> -home-user-proj
  return resolve(cwd).replace(/[\\/]/g, "-");
}

export function resolveClaudeNativeLogPath(
  cwd: string,
  nativeSessionId: string,
  claudeHome: string = join(homedir(), ".claude"),
): string {
  return join(
    claudeHome,
    "projects",
    encodeClaudeProjectDir(cwd),
    `${nativeSessionId}.jsonl`,
  );
}

/**
 * Strip our `<herdr_handoff_context>` wrapper if present so imported user prompts stay clean.
 */
export function extractCleanUserRequest(rawText: string): string {
  const match = rawText.match(
    /<current_user_request>\s*([\s\S]*?)\s*<\/current_user_request>/,
  );
  if (match && match[1] !== undefined) {
    return match[1].trim();
  }
  return rawText.trim();
}

export interface ClaudeAdapterOptions {
  bin?: string;
  claudeHome?: string;
  extraArgs?: string[];
}

export class ClaudeCodeAdapter implements ProviderAdapter {
  readonly provider = "claude" as const;
  private readonly explicitBin: string | undefined;
  private readonly claudeHome: string;
  private readonly extraArgs: string[];

  constructor(opts: ClaudeAdapterOptions = {}) {
    this.explicitBin = opts.bin;
    this.claudeHome = opts.claudeHome ?? join(homedir(), ".claude");
    this.extraArgs = opts.extraArgs ?? [];
  }

  async executeTurn(req: AdapterTurnRequest): Promise<AdapterTurnResult> {
    const isResume = Boolean(req.nativeSessionId);
    const sessionId = req.nativeSessionId ?? randomUUID();

    const args = [
      "-p",
      "--output-format",
      "stream-json",
      "--verbose",
      "--dangerously-skip-permissions",
      ...(isResume ? ["--resume", sessionId] : ["--session-id", sessionId]),
      ...this.extraArgs,
    ];

    return await new Promise<AdapterTurnResult>((resolvePromise) => {
      let child;
      try {
        const launch = planCliLaunch({
          name: "claude",
          envVar: "HERDR_HANDOFF_CLAUDE_BIN",
          explicitBin: this.explicitBin,
          args,
          cwd: req.cwd,
        });
        child = spawn(launch.command, launch.args, {
          cwd: launch.cwd,
          stdio: ["pipe", "pipe", "pipe"],
          env: launch.env,
        });
      } catch (err) {
        resolvePromise({
          outcome: "rejected_before_acceptance",
          nativeSessionId: req.nativeSessionId,
          nativeLogPath: null,
          items: [],
          assistantText: "",
          error: err instanceof Error ? err.message : String(err),
        });
        return;
      }

      let observedSessionId: string | null = isResume ? sessionId : null;
      let sawInitOrStream = false;
      let sawResult = false;
      let resultIsError = false;
      let resultText = "";
      const items: StructuredItem[] = [];
      const stderrChunks: string[] = [];
      let timedOut = false;

      const timer = req.timeoutMs
        ? setTimeout(() => {
            timedOut = true;
            child.kill("SIGTERM");
          }, req.timeoutMs)
        : null;

      child.once("error", (err) => {
        if (timer) clearTimeout(timer);
        resolvePromise({
          outcome: "rejected_before_acceptance",
          nativeSessionId: req.nativeSessionId,
          nativeLogPath: null,
          items: [],
          assistantText: "",
          error: err.message,
        });
      });

      const rl = createInterface({ input: child.stdout });
      rl.on("line", (line) => {
        const trimmed = line.trim();
        if (!trimmed) return;
        let evt: Record<string, unknown>;
        try {
          evt = JSON.parse(trimmed) as Record<string, unknown>;
        } catch {
          return;
        }

        const now = new Date().toISOString();
        const sid =
          typeof evt.session_id === "string"
            ? evt.session_id
            : typeof evt.sessionId === "string"
              ? evt.sessionId
              : null;
        if (sid) {
          observedSessionId = sid;
          sawInitOrStream = true;
        }

        if (evt.type === "system" && evt.subtype === "init") {
          sawInitOrStream = true;
        } else if (evt.type === "assistant") {
          sawInitOrStream = true;
          const msg = evt.message as
            | { content?: Array<Record<string, unknown>> }
            | undefined;
          const blocks = Array.isArray(msg?.content) ? msg.content : [];
          for (const block of blocks) {
            if (block.type === "text" && typeof block.text === "string") {
              items.push({
                id: `claude_asst_${items.length}`,
                runOrdinal: 0,
                provider: "claude",
                kind: "assistant_message",
                role: "assistant",
                text: block.text,
                timestamp: now,
              });
              resultText = block.text;
            } else if (block.type === "tool_use") {
              const name =
                typeof block.name === "string" ? block.name : "tool";
              const inputStr =
                block.input !== undefined ? JSON.stringify(block.input) : "";
              items.push({
                id:
                  typeof block.id === "string"
                    ? block.id
                    : `claude_tool_${items.length}`,
                runOrdinal: 0,
                provider: "claude",
                kind: "tool_call",
                role: "assistant",
                toolName: name,
                text: `${name}(${inputStr})`,
                timestamp: now,
              });
            }
          }
        } else if (evt.type === "user") {
          sawInitOrStream = true;
          const msg = evt.message as
            | { content?: Array<Record<string, unknown>> }
            | undefined;
          const blocks = Array.isArray(msg?.content) ? msg.content : [];
          for (const block of blocks) {
            if (block.type === "tool_result") {
              const contentText = extractContentText(block.content);
              items.push({
                id:
                  typeof block.tool_use_id === "string"
                    ? `result_${block.tool_use_id}`
                    : `claude_res_${items.length}`,
                runOrdinal: 0,
                provider: "claude",
                kind: "tool_result",
                role: "tool",
                text: contentText,
                isError: block.is_error === true,
                timestamp: now,
              });
            }
          }
        } else if (evt.type === "result") {
          sawResult = true;
          sawInitOrStream = true;
          resultIsError = evt.is_error === true;
          if (typeof evt.result === "string" && evt.result.trim().length > 0) {
            resultText = evt.result;
          }
        }
      });

      child.stderr.on("data", (chunk: Buffer) => {
        stderrChunks.push(chunk.toString("utf8"));
      });

      child.on("close", (code, signal) => {
        if (timer) clearTimeout(timer);
        const finalSessionId = observedSessionId ?? (isResume ? sessionId : null);
        const logPath = finalSessionId
          ? resolveClaudeNativeLogPath(req.cwd, finalSessionId, this.claudeHome)
          : null;
        const existingLogPath =
          logPath && existsSync(logPath) ? logPath : null;

        if (sawResult && !resultIsError && code === 0) {
          resolvePromise({
            outcome: "accepted_completed",
            nativeSessionId: finalSessionId ?? sessionId,
            nativeLogPath: existingLogPath,
            items,
            assistantText: resultText,
          });
          return;
        }

        const errMsg =
          stderrChunks.join("").trim() ||
          (timedOut
            ? `claude timed out after ${req.timeoutMs}ms`
            : `claude exited with code=${code} signal=${signal}`);

        if (!sawInitOrStream && !existingLogPath) {
          resolvePromise({
            outcome: "rejected_before_acceptance",
            nativeSessionId: req.nativeSessionId,
            nativeLogPath: null,
            items,
            assistantText: resultText,
            error: errMsg,
          });
          return;
        }

        resolvePromise({
          outcome: "ambiguous_interrupted",
          nativeSessionId: finalSessionId,
          nativeLogPath: existingLogPath,
          items,
          assistantText: resultText,
          error: errMsg,
        });
      });

      // A program that ends before it has read the prompt breaks the pipe. Its exit code already says why;
      // without a listener this error would end the whole server.
      child.stdin.on("error", () => {});
      child.stdin.write(req.effectivePrompt);
      child.stdin.end();
    });
  }

  async probeDelivery(params: {
    nativeSessionId: string | null;
    nativeLogPath: string | null;
    handoffId: string;
    cwd: string;
  }): Promise<DeliveryProbeResult> {
    const candidatePath =
      params.nativeLogPath ??
      (params.nativeSessionId
        ? resolveClaudeNativeLogPath(
            params.cwd,
            params.nativeSessionId,
            this.claudeHome,
          )
        : null);

    if (!candidatePath || !existsSync(candidatePath)) {
      return params.nativeSessionId ? "unknown" : "not_delivered";
    }

    try {
      const content = readFileSync(candidatePath, "utf8");
      if (
        content.includes(`handoff_id="${params.handoffId}"`) ||
        content.includes(`handoff_id=\\"${params.handoffId}\\"`)
      ) {
        return "delivered";
      }
      return "not_delivered";
    } catch {
      return "unknown";
    }
  }

  async importNativeLog(params: {
    logPath: string;
    startOrdinal: number;
  }): Promise<ThreadRun[]> {
    return parseClaudeNativeLog(params.logPath, params.startOrdinal);
  }
}

function extractContentText(content: unknown): string {
  if (typeof content === "string") return content;
  if (Array.isArray(content)) {
    return content
      .map((part) => {
        if (typeof part === "string") return part;
        if (part && typeof part === "object" && "text" in part) {
          return String((part as { text: unknown }).text ?? "");
        }
        return JSON.stringify(part);
      })
      .filter(Boolean)
      .join("\n");
  }
  if (content && typeof content === "object") {
    return JSON.stringify(content);
  }
  return "";
}

/**
 * Parse a real Claude Code native JSONL session log (`~/.claude/projects/<dir>/<uuid>.jsonl`)
 * into structured `ThreadRun[]` without touching PTY scrollback.
 */
export function parseClaudeNativeLog(
  logPath: string,
  startOrdinal: number = 1,
): ThreadRun[] {
  const raw = readFileSync(logPath, "utf8");
  const lines = raw.split(/\r?\n/).filter((l) => l.trim().length > 0);
  const runs: ThreadRun[] = [];
  let currentRun: ThreadRun | null = null;
  let ordinal = startOrdinal;

  for (const line of lines) {
    let rec: Record<string, unknown>;
    try {
      rec = JSON.parse(line) as Record<string, unknown>;
    } catch {
      continue;
    }

    const type = rec.type;
    const ts =
      typeof rec.timestamp === "string"
        ? rec.timestamp
        : new Date().toISOString();
    const sessionId =
      typeof rec.sessionId === "string"
        ? rec.sessionId
        : typeof rec.session_id === "string"
          ? rec.session_id
          : null;
    const uuid =
      typeof rec.uuid === "string" ? rec.uuid : `line_${runs.length}`;

    if (type === "user" && rec.isSidechain !== true) {
      const msg = rec.message as { content?: unknown } | undefined;
      const content = msg?.content;

      // Distinguish a real user turn from a tool_result message
      const isToolResultOnly =
        Array.isArray(content) &&
        content.length > 0 &&
        content.every(
          (b) =>
            b &&
            typeof b === "object" &&
            (b as { type?: unknown }).type === "tool_result",
        );

      if (isToolResultOnly && currentRun) {
        for (const block of content as Array<Record<string, unknown>>) {
          currentRun.items.push({
            id:
              typeof block.tool_use_id === "string"
                ? `res_${block.tool_use_id}`
                : `${uuid}_res`,
            runOrdinal: currentRun.ordinal,
            provider: "claude",
            kind: "tool_result",
            role: "tool",
            text: extractContentText(block.content),
            isError: block.is_error === true,
            timestamp: ts,
          });
        }
        continue;
      }

      const rawText = extractContentText(content);
      const cleanPrompt = extractCleanUserRequest(rawText);
      if (!cleanPrompt) continue;

      currentRun = {
        id: `claude_log_${uuid}`,
        ordinal: ordinal++,
        provider: "claude",
        nativeSessionId: sessionId,
        status: "completed",
        prompt: cleanPrompt,
        items: [
          {
            id: `claude_user_${uuid}`,
            runOrdinal: ordinal - 1,
            provider: "claude",
            kind: "user_message",
            role: "user",
            text: cleanPrompt,
            timestamp: ts,
          },
        ],
        startedAt: ts,
        completedAt: ts,
      };
      runs.push(currentRun);
    } else if (type === "assistant" && rec.isSidechain !== true && currentRun) {
      const msg = rec.message as { content?: unknown } | undefined;
      const blocks = Array.isArray(msg?.content) ? msg.content : [];
      for (let i = 0; i < blocks.length; i++) {
        const block = blocks[i] as Record<string, unknown>;
        if (block.type === "text" && typeof block.text === "string") {
          currentRun.items.push({
            id: `claude_asst_${uuid}_${i}`,
            runOrdinal: currentRun.ordinal,
            provider: "claude",
            kind: "assistant_message",
            role: "assistant",
            text: block.text,
            timestamp: ts,
          });
        } else if (block.type === "tool_use") {
          const name = typeof block.name === "string" ? block.name : "tool";
          currentRun.items.push({
            id:
              typeof block.id === "string"
                ? block.id
                : `claude_tool_${uuid}_${i}`,
            runOrdinal: currentRun.ordinal,
            provider: "claude",
            kind: "tool_call",
            role: "assistant",
            toolName: name,
            text: `${name}(${JSON.stringify(block.input ?? {})})`,
            timestamp: ts,
          });
        }
      }
      currentRun.completedAt = ts;
    }
  }

  return runs;
}
