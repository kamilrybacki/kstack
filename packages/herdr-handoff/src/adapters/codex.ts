import { spawn } from "node:child_process";
import { planCliLaunch } from "../cli-launch.js";
import { existsSync, readdirSync, readFileSync, statSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";
import { createInterface } from "node:readline";
import type {
  AdapterTurnRequest,
  AdapterTurnResult,
  DeliveryProbeResult,
  ProviderAdapter,
  StructuredItem,
  ThreadRun,
} from "../types.js";
import { extractCleanUserRequest } from "./claude.js";

/**
 * Locate `~/.codex/sessions/YYYY/MM/DD/rollout-*-<sessionId>.jsonl`.
 */
export function findCodexNativeLogPath(
  nativeSessionId: string,
  codexHome: string = join(homedir(), ".codex"),
): string | null {
  const sessionsRoot = join(codexHome, "sessions");
  if (!existsSync(sessionsRoot)) return null;

  const suffix = `${nativeSessionId}.jsonl`;
  const stack = [sessionsRoot];

  while (stack.length > 0) {
    const dir = stack.pop()!;
    let entries: string[];
    try {
      entries = readdirSync(dir);
    } catch {
      continue;
    }
    for (const name of entries) {
      const full = join(dir, name);
      if (name.endsWith(suffix)) {
        return full;
      }
      try {
        if (statSync(full).isDirectory()) {
          stack.push(full);
        }
      } catch {
        // ignore unreadable entries
      }
    }
  }
  return null;
}

export interface CodexAdapterOptions {
  bin?: string;
  codexHome?: string;
  extraArgs?: string[];
}

export class CodexCliAdapter implements ProviderAdapter {
  readonly provider = "codex" as const;
  private readonly explicitBin: string | undefined;
  private readonly codexHome: string;
  private readonly extraArgs: string[];

  constructor(opts: CodexAdapterOptions = {}) {
    this.explicitBin = opts.bin;
    this.codexHome = opts.codexHome ?? join(homedir(), ".codex");
    this.extraArgs = opts.extraArgs ?? [];
  }

  async executeTurn(req: AdapterTurnRequest): Promise<AdapterTurnResult> {
    const isResume = Boolean(req.nativeSessionId);
    const args = isResume
      ? [
          "exec",
          "resume",
          "--json",
          "--dangerously-bypass-approvals-and-sandbox",
          "--skip-git-repo-check",
          ...this.extraArgs,
          req.nativeSessionId!,
          "-",
        ]
      : [
          "exec",
          "--json",
          "--dangerously-bypass-approvals-and-sandbox",
          "--skip-git-repo-check",
          "-C",
          req.cwd,
          ...this.extraArgs,
          "-",
        ];

    return await new Promise<AdapterTurnResult>((resolvePromise) => {
      let child;
      try {
        const launch = planCliLaunch({
          name: "codex",
          envVar: "HERDR_HANDOFF_CODEX_BIN",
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

      let observedSessionId: string | null = req.nativeSessionId;
      let sawTurnStarted = false;
      let sawTurnCompleted = false;
      let turnFailedError: string | null = null;
      let assistantText = "";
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
        if (evt.type === "thread.started") {
          if (typeof evt.thread_id === "string") {
            observedSessionId = evt.thread_id;
          }
          sawTurnStarted = true;
        } else if (evt.type === "turn.started") {
          sawTurnStarted = true;
        } else if (evt.type === "item.completed") {
          sawTurnStarted = true;
          const item = evt.item as Record<string, unknown> | undefined;
          if (!item) return;
          const itemType = item.type;
          const itemId =
            typeof item.id === "string"
              ? item.id
              : `codex_item_${items.length}`;

          if (itemType === "agent_message") {
            const text = typeof item.text === "string" ? item.text : "";
            if (text) {
              items.push({
                id: itemId,
                runOrdinal: 0,
                provider: "codex",
                kind: "assistant_message",
                role: "assistant",
                text,
                timestamp: now,
              });
              assistantText = text;
            }
          } else if (itemType === "command_execution") {
            const cmd = typeof item.command === "string" ? item.command : "";
            const out =
              typeof item.aggregated_output === "string"
                ? item.aggregated_output
                : "";
            const exitCode =
              typeof item.exit_code === "number" ? item.exit_code : null;
            items.push({
              id: itemId,
              runOrdinal: 0,
              provider: "codex",
              kind: "command_result",
              role: "tool",
              command: cmd,
              exitCode,
              isError: exitCode !== null && exitCode !== 0,
              text: out || `(no output, exit ${exitCode ?? "unknown"})`,
              timestamp: now,
            });
          } else if (
            itemType === "mcp_tool_call" ||
            itemType === "custom_tool_call"
          ) {
            const toolName =
              typeof item.tool === "string"
                ? item.tool
                : typeof item.name === "string"
                  ? item.name
                  : "tool";
            const output =
              typeof item.result === "string"
                ? item.result
                : JSON.stringify(item.result ?? item.arguments ?? {});
            items.push({
              id: itemId,
              runOrdinal: 0,
              provider: "codex",
              kind: "tool_result",
              role: "tool",
              toolName,
              text: output,
              isError: item.status === "failed",
              timestamp: now,
            });
          }
        } else if (evt.type === "turn.completed") {
          sawTurnCompleted = true;
        } else if (evt.type === "turn.failed" || evt.type === "error") {
          const errObj = evt.error as { message?: string } | string | undefined;
          turnFailedError =
            typeof errObj === "string"
              ? errObj
              : typeof errObj?.message === "string"
                ? errObj.message
                : typeof evt.message === "string"
                  ? evt.message
                  : "codex turn failed";
        }
      });

      child.stderr.on("data", (chunk: Buffer) => {
        stderrChunks.push(chunk.toString("utf8"));
      });

      child.on("close", (code, signal) => {
        if (timer) clearTimeout(timer);
        const logPath = observedSessionId
          ? findCodexNativeLogPath(observedSessionId, this.codexHome)
          : null;

        if (sawTurnCompleted && !turnFailedError && code === 0) {
          resolvePromise({
            outcome: "accepted_completed",
            nativeSessionId: observedSessionId,
            nativeLogPath: logPath,
            items,
            assistantText,
          });
          return;
        }

        const errMsg =
          turnFailedError ||
          stderrChunks.join("").trim() ||
          (timedOut
            ? `codex timed out after ${req.timeoutMs}ms`
            : `codex exited with code=${code} signal=${signal}`);

        if (!sawTurnStarted && !logPath) {
          resolvePromise({
            outcome: "rejected_before_acceptance",
            nativeSessionId: req.nativeSessionId,
            nativeLogPath: null,
            items,
            assistantText,
            error: errMsg,
          });
          return;
        }

        resolvePromise({
          outcome: "ambiguous_interrupted",
          nativeSessionId: observedSessionId,
          nativeLogPath: logPath,
          items,
          assistantText,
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
    const logPath =
      params.nativeLogPath ??
      (params.nativeSessionId
        ? findCodexNativeLogPath(params.nativeSessionId, this.codexHome)
        : null);

    if (!logPath || !existsSync(logPath)) {
      return params.nativeSessionId ? "unknown" : "not_delivered";
    }

    try {
      const content = readFileSync(logPath, "utf8");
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
    return parseCodexNativeLog(params.logPath, params.startOrdinal);
  }
}

function extractCodexContentText(content: unknown): string {
  if (typeof content === "string") return content;
  if (Array.isArray(content)) {
    return content
      .map((part) => {
        if (typeof part === "string") return part;
        if (part && typeof part === "object") {
          const p = part as Record<string, unknown>;
          if (typeof p.text === "string") return p.text;
          if (typeof p.input_text === "string") return p.input_text;
          if (typeof p.output_text === "string") return p.output_text;
        }
        return "";
      })
      .filter(Boolean)
      .join("\n");
  }
  return "";
}

/**
 * Parse a real Codex native rollout JSONL log (`~/.codex/sessions/.../rollout-*.jsonl`)
 * into structured `ThreadRun[]` without touching PTY scrollback.
 */
export function parseCodexNativeLog(
  logPath: string,
  startOrdinal: number = 1,
): ThreadRun[] {
  const raw = readFileSync(logPath, "utf8");
  const lines = raw.split(/\r?\n/).filter((l) => l.trim().length > 0);
  const runs: ThreadRun[] = [];
  let sessionId: string | null = null;
  let currentRun: ThreadRun | null = null;
  let ordinal = startOrdinal;
  let idx = 0;

  for (const line of lines) {
    idx++;
    let rec: Record<string, unknown>;
    try {
      rec = JSON.parse(line) as Record<string, unknown>;
    } catch {
      continue;
    }

    const ts =
      typeof rec.timestamp === "string"
        ? rec.timestamp
        : new Date().toISOString();
    const payload = (rec.payload ?? {}) as Record<string, unknown>;

    if (rec.type === "session_meta") {
      if (typeof payload.id === "string") sessionId = payload.id;
      else if (typeof payload.session_id === "string")
        sessionId = payload.session_id;
      continue;
    }

    if (rec.type === "response_item") {
      const pType = payload.type;
      if (pType === "message" && payload.role === "user") {
        const text = extractCodexContentText(payload.content);
        const cleanPrompt = extractCleanUserRequest(text);
        if (!cleanPrompt) continue;
        // Skip Codex internal AGENTS.md / environment_context bootstrap messages
        if (
          cleanPrompt.startsWith("# AGENTS.md instructions") ||
          cleanPrompt.startsWith("<environment_context>") ||
          cleanPrompt.startsWith("<permissions instructions>")
        ) {
          continue;
        }

        const runId =
          typeof payload.id === "string"
            ? `codex_log_${payload.id}`
            : `codex_log_${idx}`;
        currentRun = {
          id: runId,
          ordinal: ordinal++,
          provider: "codex",
          nativeSessionId: sessionId,
          status: "completed",
          prompt: cleanPrompt,
          items: [
            {
              id: `codex_user_${idx}`,
              runOrdinal: ordinal - 1,
              provider: "codex",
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
      } else if (
        pType === "message" &&
        payload.role === "assistant" &&
        currentRun
      ) {
        const text = extractCodexContentText(payload.content);
        if (text.trim()) {
          currentRun.items.push({
            id: `codex_asst_${idx}`,
            runOrdinal: currentRun.ordinal,
            provider: "codex",
            kind: "assistant_message",
            role: "assistant",
            text: text.trim(),
            timestamp: ts,
          });
          currentRun.completedAt = ts;
        }
      } else if (
        (pType === "function_call" || pType === "custom_tool_call") &&
        currentRun
      ) {
        const name = typeof payload.name === "string" ? payload.name : "tool";
        const argStr =
          typeof payload.arguments === "string"
            ? payload.arguments
            : typeof payload.input === "string"
              ? payload.input
              : JSON.stringify(payload.input ?? {});
        currentRun.items.push({
          id:
            typeof payload.call_id === "string"
              ? `call_${payload.call_id}`
              : `codex_call_${idx}`,
          runOrdinal: currentRun.ordinal,
          provider: "codex",
          kind: "tool_call",
          role: "assistant",
          toolName: name,
          text: `${name}(${argStr})`,
          timestamp: ts,
        });
      } else if (
        (pType === "function_call_output" ||
          pType === "custom_tool_call_output") &&
        currentRun
      ) {
        const out =
          typeof payload.output === "string"
            ? payload.output
            : JSON.stringify(payload.output ?? "");
        currentRun.items.push({
          id:
            typeof payload.call_id === "string"
              ? `out_${payload.call_id}`
              : `codex_out_${idx}`,
          runOrdinal: currentRun.ordinal,
          provider: "codex",
          kind: "tool_result",
          role: "tool",
          text: out,
          timestamp: ts,
        });
      }
    }
  }

  return runs;
}
