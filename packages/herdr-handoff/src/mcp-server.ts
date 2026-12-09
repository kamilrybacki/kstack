#!/usr/bin/env node
// herdr-handoff-mcp: stdio MCP server for managing logical threads, N-agent
// delta handoffs (claude, codex, agy, pi, opencode, ...), delivery cursors,
// and hc terminals — designed to sit behind Splicedock.

import { createServer, type IncomingMessage, type ServerResponse } from "node:http";
import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { StdioServerTransport } from "@modelcontextprotocol/sdk/server/stdio.js";
import { StreamableHTTPServerTransport } from "@modelcontextprotocol/sdk/server/streamableHttp.js";
import { z } from "zod";
import { ClaudeCodeAdapter } from "./adapters/claude.js";
import { CodexCliAdapter } from "./adapters/codex.js";
import { discoverOtherNativeSessions } from "./auto-discover.js";
import { AutoTakeoverEngine } from "./auto-takeover.js";
import { HcBridge } from "./hc-bridge.js";
import { HttpThreadStore } from "./http-store.js";
import {
  ContextHandoffDeliveryUncertainError,
  HandoffOrchestrator,
} from "./orchestrator.js";
import { PostgresThreadStore } from "./postgres-store.js";
import { SqliteThreadStore } from "./sqlite-store.js";
import { defaultStateDir, type ThreadStoreBackend } from "./store.js";
import {
  assertValidProvider,
  DEFAULT_HISTORY_BUDGET,
  type StructuredItem,
} from "./types.js";

const VERSION = "0.1.0";

const INSTRUCTIONS = `herdr-handoff manages logical conversation threads and deterministic delta handoffs across ANY coding agents (claude, codex, agy, pi, opencode, or custom) sharing a PostgreSQL or SQLite store.

Typical automated takeover / orchestration flow:
1. Before an agent executes a turn in a repo/worktree, call handoff_get_prompt_context with its provider name and cwd (or threadId). If other agents ran turns since this agent's cursor, it returns a budget-capped <herdr_handoff_context> block (full history on first takeover, strictly delta on return) and marks delivery pending.
2. After the agent finishes its turn, call handoff_record_turn to persist the structured turn and commit delivery (advancing deliveredUpToOrdinal).
3. To actively drive claude or codex CLI in one call (with optional failover), call handoff_switch_and_run.
4. Never blindly re-inject after an uncertain delivery — inspect handoff_get_thread and call handoff_resolve_delivery if needed.`;

type ToolResult = {
  content: { type: "text"; text: string }[];
  isError?: boolean;
};

const jsonResult = (v: unknown): ToolResult => ({
  content: [{ type: "text", text: JSON.stringify(v, null, 2) }],
});

const failResult = (err: unknown): ToolResult => ({
  content: [
    {
      type: "text",
      text:
        err instanceof ContextHandoffDeliveryUncertainError
          ? `UNCERTAIN_DELIVERY: ${err.message}`
          : err instanceof Error
            ? err.message
            : String(err),
    },
  ],
  isError: true,
});

function createStoreFromEnv(): ThreadStoreBackend {
  if (process.env.HERDR_HANDOFF_DATABASE_URL) {
    return new PostgresThreadStore({
      connectionString: process.env.HERDR_HANDOFF_DATABASE_URL,
      schema: process.env.HERDR_HANDOFF_PG_SCHEMA,
    });
  }
  if (process.env.HERDR_HANDOFF_URL) {
    return new HttpThreadStore({
      baseUrl: process.env.HERDR_HANDOFF_URL,
      token: process.env.HERDR_HANDOFF_TOKEN,
    });
  }
  return new SqliteThreadStore(defaultStateDir());
}

export function createHandoffMcpServer(store: ThreadStoreBackend): McpServer {
  const orchestrator = new HandoffOrchestrator(store, [
    new ClaudeCodeAdapter(),
    new CodexCliAdapter(),
  ]);

  const server = new McpServer(
    { name: "herdr-handoff", version: VERSION },
    { instructions: INSTRUCTIONS },
  );

  server.registerTool(
    "handoff_list_threads",
    {
      description:
        "List logical handoff threads (lightweight summaries with cwd, activeProvider, runCount, and per-agent cursors).",
      inputSchema: {
        limit: z
          .number()
          .int()
          .min(1)
          .max(200)
          .optional()
          .describe("Maximum number of threads to return (default 50)."),
      },
    },
    async ({ limit }) => {
      try {
        const all = await store.list();
        return jsonResult({
          total: all.length,
          threads: all.slice(0, limit ?? 50),
        });
      } catch (err) {
        return failResult(err);
      }
    },
  );

  server.registerTool(
    "handoff_get_thread",
    {
      description:
        "Inspect one logical thread by threadId or cwd: sessions, delivery cursors, handoffs, and recent runs.",
      inputSchema: {
        threadId: z.string().optional().describe("Logical thread ID."),
        cwd: z
          .string()
          .optional()
          .describe("Working directory / worktree path (used if threadId is omitted)."),
        includeItems: z
          .boolean()
          .optional()
          .describe("Include full structured items of each run (default false to keep output small)."),
      },
    },
    async ({ threadId, cwd, includeItems }) => {
      try {
        const thread = threadId
          ? await store.load(threadId)
          : cwd
            ? await store.findByCwd(cwd)
            : null;
        if (!thread) {
          throw new Error(
            threadId
              ? `Thread not found: ${threadId}`
              : `No thread found for cwd: ${cwd ?? "(missing threadId or cwd)"}`,
          );
        }
        if (includeItems) {
          return jsonResult(thread);
        }
        return jsonResult({
          id: thread.id,
          cwd: thread.cwd,
          gitRoot: thread.gitRoot,
          gitBranch: thread.gitBranch,
          activeProvider: thread.activeProvider,
          parentTerminal: thread.parentTerminal,
          parentProvider: thread.parentProvider,
          updatedAt: thread.updatedAt,
          sessions: thread.sessions,
          runs: thread.runs.map((r) => ({
            id: r.id,
            ordinal: r.ordinal,
            provider: r.provider,
            status: r.status,
            prompt: r.prompt,
            itemCount: r.items.length,
            startedAt: r.startedAt,
            completedAt: r.completedAt,
          })),
          handoffs: thread.handoffs.map((h) => ({
            id: h.id,
            fromProviders: h.fromProviders,
            toProvider: h.toProvider,
            coveredRunOrdinals: h.coveredRunOrdinals,
            strategy: h.strategy,
            omittedItems: h.omittedItems,
            delivery: h.delivery,
          })),
        });
      } catch (err) {
        return failResult(err);
      }
    },
  );

  server.registerTool(
    "handoff_init_thread",
    {
      description:
        "Create (or resolve existing) logical thread for a working directory / git worktree.",
      inputSchema: {
        cwd: z.string().describe("Absolute path to workspace / git worktree."),
        provider: z
          .string()
          .optional()
          .describe("Initial agent name (default: claude)."),
        threadId: z
          .string()
          .optional()
          .describe("Optional explicit thread ID."),
        parentTerminal: z
          .string()
          .optional()
          .describe(
            "Optional supervisor hc terminal address/name (e.g. 't4') to notify when another agent finishes a turn on this thread.",
          ),
        parentProvider: z
          .string()
          .optional()
          .describe(
            "Provider running in parentTerminal (defaults to `provider` when parentTerminal is set; prevents self-pinging).",
          ),
      },
    },
    async ({ cwd, provider, threadId, parentTerminal, parentProvider }) => {
      try {
        const initialProvider = assertValidProvider(provider ?? "claude");
        const engine = new AutoTakeoverEngine(store, {
          threadIdOverride: threadId,
        });
        let thread = await engine.resolveOrCreateThread(cwd, initialProvider);
        if (parentTerminal !== undefined) {
          const pProv = parentProvider
            ? assertValidProvider(parentProvider)
            : initialProvider;
          thread = await store.setParent(thread.id, parentTerminal, pProv);
        }
        return jsonResult({
          id: thread.id,
          cwd: thread.cwd,
          gitRoot: thread.gitRoot,
          gitBranch: thread.gitBranch,
          activeProvider: thread.activeProvider,
          parentTerminal: thread.parentTerminal,
          parentProvider: thread.parentProvider,
          sessions: thread.sessions,
        });
      } catch (err) {
        return failResult(err);
      }
    },
  );

  server.registerTool(
    "handoff_set_parent",
    {
      description:
        "Attach or clear a supervisor hc terminal (`parentTerminal`) on a thread so child agents automatically notify the supervisor on Stop.",
      inputSchema: {
        threadId: z.string().describe("Logical thread ID."),
        parentTerminal: z
          .string()
          .nullable()
          .describe("Supervisor hc terminal address/name (e.g. 't4'), or null to disable."),
        parentProvider: z
          .string()
          .nullable()
          .optional()
          .describe("Provider running in parentTerminal (prevents self-pinging)."),
      },
    },
    async ({ threadId, parentTerminal, parentProvider }) => {
      try {
        const pProv =
          parentProvider && parentProvider.trim()
            ? assertValidProvider(parentProvider)
            : null;
        const thread = await store.setParent(threadId, parentTerminal, pProv);
        return jsonResult({
          threadId: thread.id,
          parentTerminal: thread.parentTerminal,
          parentProvider: thread.parentProvider,
        });
      } catch (err) {
        return failResult(err);
      }
    },
  );

  server.registerTool(
    "handoff_get_prompt_context",
    {
      description:
        "Automatic takeover read for ANY agent (claude, codex, agy, pi, opencode, custom). Auto-syncs other local native logs, reconciles unresolved handoffs, and returns budget-capped full or delta <herdr_handoff_context> if other agents have unseen turns.",
      inputSchema: {
        provider: z
          .string()
          .describe("Target agent taking over (e.g. claude, codex, agy, pi, opencode)."),
        cwd: z.string().describe("Workspace / git worktree path."),
        threadId: z.string().optional().describe("Optional explicit thread ID."),
        sessionId: z
          .string()
          .optional()
          .describe("Native session/conversation ID of the target agent."),
        maxChars: z
          .number()
          .int()
          .min(200)
          .max(100_000)
          .optional()
          .describe("Optional character budget override (default 12000)."),
      },
    },
    async ({ provider, cwd, threadId, sessionId, maxChars }) => {
      try {
        const p = assertValidProvider(provider);
        const engine = new AutoTakeoverEngine(store, {
          threadIdOverride: threadId,
          budget: maxChars
            ? { ...DEFAULT_HISTORY_BUDGET, maxChars }
            : DEFAULT_HISTORY_BUDGET,
        });
        const res = await engine.handlePromptSubmit(p, {
          cwd,
          session_id: sessionId,
        });
        return jsonResult({
          threadId: res.threadId,
          injected: res.injected,
          syncedOtherRuns: res.syncedOtherRuns,
          reconciledCount: res.reconciledCount,
          handoffId: res.handoff?.id ?? null,
          strategy: res.handoff?.strategy ?? null,
          coveredRunOrdinals: res.handoff?.coveredRunOrdinals ?? null,
          omittedItems: res.handoff?.omittedItems ?? 0,
          additionalContext: res.additionalContext,
        });
      } catch (err) {
        return failResult(err);
      }
    },
  );

  server.registerTool(
    "handoff_record_turn",
    {
      description:
        "Universal turn commit for ANY agent (agy, pi, opencode, claude, codex, custom). Persists the completed turn into the shared store and confirms any pending handoff as delivered, advancing deliveredUpToOrdinal.",
      inputSchema: {
        provider: z.string().describe("Agent that completed the turn."),
        cwd: z.string().describe("Workspace / git worktree path."),
        prompt: z.string().describe("Clean user instruction for this turn."),
        response: z.string().describe("Final assistant response or summary."),
        threadId: z.string().optional().describe("Optional explicit thread ID."),
        sessionId: z
          .string()
          .optional()
          .describe("Native session/conversation ID of the agent."),
        toolResults: z
          .array(
            z.object({
              toolName: z.string().optional(),
              command: z.string().optional(),
              exitCode: z.number().int().nullable().optional(),
              isError: z.boolean().optional(),
              text: z.string(),
            }),
          )
          .optional()
          .describe("Optional structured tool/command outputs from this turn."),
      },
    },
    async ({
      provider,
      cwd,
      prompt,
      response,
      threadId,
      sessionId,
      toolResults,
    }) => {
      try {
        const p = assertValidProvider(provider);
        const engine = new AutoTakeoverEngine(store, {
          threadIdOverride: threadId,
        });
        const now = new Date().toISOString();
        const extraItems: StructuredItem[] = (toolResults ?? []).map(
          (tr, idx) => ({
            id: `tool_${idx}`,
            runOrdinal: 0,
            provider: p,
            kind: tr.command ? "command_result" : "tool_result",
            role: "tool",
            text: tr.text,
            ...(tr.toolName ? { toolName: tr.toolName } : {}),
            ...(tr.command ? { command: tr.command } : {}),
            ...(tr.exitCode !== undefined ? { exitCode: tr.exitCode } : {}),
            ...(tr.isError ? { isError: true } : {}),
            timestamp: now,
          }),
        );

        const res = await engine.recordCompletedTurn({
          provider: p,
          cwd,
          prompt,
          response,
          nativeSessionId: sessionId,
          extraItems,
        });
        return jsonResult({
          threadId: res.thread.id,
          runOrdinal: res.runOrdinal,
          confirmedHandoffs: res.confirmedHandoffs,
          parentTerminal: res.thread.parentTerminal,
          parentProvider: res.thread.parentProvider,
          session: res.thread.sessions[p],
        });
      } catch (err) {
        return failResult(err);
      }
    },
  );

  server.registerTool(
    "handoff_switch_and_run",
    {
      description:
        "Actively switch a thread to claude or codex CLI and execute a turn with automatic full/delta handoff (and optional fallbackProvider if the primary fails or hits quota).",
      inputSchema: {
        toProvider: z
          .enum(["claude", "codex"])
          .describe("Target CLI adapter to execute."),
        prompt: z.string().describe("Current instruction for the target CLI."),
        cwd: z
          .string()
          .optional()
          .describe("Workspace path (required if threadId is omitted)."),
        threadId: z.string().optional().describe("Existing logical thread ID."),
        fallbackProvider: z
          .enum(["claude", "codex"])
          .optional()
          .describe("Optional fallback CLI if primary fails/interrupts."),
        maxChars: z.number().int().min(200).max(100_000).optional(),
        timeoutMs: z.number().int().min(1000).max(600_000).optional(),
      },
    },
    async ({
      toProvider,
      prompt,
      cwd,
      threadId,
      fallbackProvider,
      maxChars,
      timeoutMs,
    }) => {
      try {
        let resolvedId = threadId;
        if (!resolvedId) {
          if (!cwd) throw new Error("Provide either threadId or cwd.");
          const engine = new AutoTakeoverEngine(store);
          const t = await engine.resolveOrCreateThread(cwd, toProvider);
          resolvedId = t.id;
        }

        // Auto-sync other local native logs before executing
        const currentThread = await store.load(resolvedId);
        const engine = new AutoTakeoverEngine(store, {
          threadIdOverride: resolvedId,
        });
        for (const disc of discoverOtherNativeSessions(
          toProvider,
          currentThread.cwd,
        )) {
          await engine.syncProviderFromDisk({
            thread: currentThread,
            provider: disc.provider,
            explicitLogPath: disc.logPath,
            explicitSessionId: disc.nativeSessionId,
          });
        }

        const budget = maxChars
          ? { ...DEFAULT_HISTORY_BUDGET, maxChars }
          : DEFAULT_HISTORY_BUDGET;

        let res = await orchestrator.sendTurn({
          threadId: resolvedId,
          provider: toProvider,
          prompt,
          budget,
          timeoutMs,
        });

        let usedFallback = false;
        if (
          res.run.status !== "completed" &&
          fallbackProvider &&
          fallbackProvider !== toProvider
        ) {
          res = await orchestrator.sendTurn({
            threadId: resolvedId,
            provider: fallbackProvider,
            prompt,
            budget,
            timeoutMs,
          });
          usedFallback = true;
        }

        const assistantText = res.run.items
          .filter((i) => i.kind === "assistant_message")
          .map((i) => i.text)
          .join("\n\n");

        return jsonResult({
          threadId: res.thread.id,
          usedFallback,
          provider: res.run.provider,
          runOrdinal: res.run.ordinal,
          status: res.run.status,
          error: res.run.error ?? null,
          handoff: res.handoff
            ? {
                id: res.handoff.id,
                strategy: res.handoff.strategy,
                coveredRunOrdinals: res.handoff.coveredRunOrdinals,
                deliveryStatus: res.handoff.delivery.status,
              }
            : null,
          assistantText,
        });
      } catch (err) {
        return failResult(err);
      }
    },
  );

  server.registerTool(
    "handoff_resolve_delivery",
    {
      description:
        "Manually resolve an uncertain handoff as delivered or unsent after inspecting the target session.",
      inputSchema: {
        threadId: z.string(),
        handoffId: z.string(),
        resolution: z.enum(["delivered", "unsent"]),
      },
    },
    async ({ threadId, handoffId, resolution }) => {
      try {
        const thread = await orchestrator.resolveHandoff({
          threadId,
          handoffId,
          resolution,
        });
        const h = thread.handoffs.find((x) => x.id === handoffId);
        return jsonResult({
          threadId: thread.id,
          handoffId,
          delivery: h?.delivery ?? null,
          session: h ? thread.sessions[h.toProvider] : null,
        });
      } catch (err) {
        return failResult(err);
      }
    },
  );

  server.registerTool(
    "handoff_open_terminal",
    {
      description:
        "Open or resume an interactive Herdr (hc) terminal for an agent in the thread's cwd/worktree, labeled with herdr.thread and herdr.provider.",
      inputSchema: {
        threadId: z.string(),
        provider: z
          .string()
          .optional()
          .describe("Agent to open (defaults to thread.activeProvider)."),
        terminalName: z.string().optional(),
      },
    },
    async ({ threadId, provider, terminalName }) => {
      try {
        const thread = await store.load(threadId);
        const target = assertValidProvider(provider ?? thread.activeProvider);
        const hc = new HcBridge();
        const opened = hc.openInteractiveTerminal({
          thread,
          provider: target,
          terminalName,
        });
        await store.setHcTerminal(thread.id, target, opened.address);
        return jsonResult({
          threadId: thread.id,
          provider: target,
          address: opened.address,
          cwd: thread.cwd,
          command: opened.command,
        });
      } catch (err) {
        return failResult(err);
      }
    },
  );

  return server;
}

async function runHttp(host: string, port: number): Promise<void> {
  const store = createStoreFromEnv();

  const httpServer = createServer(
    async (req: IncomingMessage, res: ServerResponse) => {
      const url = new URL(
        req.url ?? "/",
        `http://${req.headers.host ?? "localhost"}`,
      );

      if (req.method === "GET" && url.pathname === "/health") {
        const body = JSON.stringify({
          ok: true,
          service: "herdr-handoff-mcp",
          version: VERSION,
          backend: process.env.HERDR_HANDOFF_DATABASE_URL
            ? "postgres"
            : process.env.HERDR_HANDOFF_URL
              ? "http"
              : "sqlite",
        });
        res.writeHead(200, {
          "content-type": "application/json; charset=utf-8",
          "content-length": Buffer.byteLength(body),
        });
        res.end(body);
        return;
      }

      if (url.pathname !== "/mcp") {
        res.writeHead(404, { "content-type": "application/json" });
        res.end(JSON.stringify({ error: "Not found. Use POST /mcp or GET /health." }));
        return;
      }

      // Stateless Streamable HTTP MCP transport (matches Cellarette/Splicedock mcp_proxy)
      const server = createHandoffMcpServer(store);
      const transport = new StreamableHTTPServerTransport({
        sessionIdGenerator: undefined,
      });
      res.on("close", () => {
        transport.close().catch(() => {});
        server.close().catch(() => {});
      });

      try {
        await server.connect(transport);
        await transport.handleRequest(req, res);
      } catch (err) {
        if (!res.headersSent) {
          res.writeHead(500, { "content-type": "application/json" });
          res.end(
            JSON.stringify({
              jsonrpc: "2.0",
              error: {
                code: -32603,
                message: err instanceof Error ? err.message : String(err),
              },
              id: null,
            }),
          );
        }
      }
    },
  );

  await new Promise<void>((resolve, reject) => {
    httpServer.once("error", reject);
    httpServer.listen(port, host, () => resolve());
  });

  console.error(
    `[herdr-handoff-mcp] Streamable HTTP listening on http://${host}:${port}/mcp`,
  );

  const shutdown = async () => {
    await new Promise<void>((resolve) => httpServer.close(() => resolve()));
    await store.close();
    process.exit(0);
  };
  process.on("SIGINT", shutdown);
  process.on("SIGTERM", shutdown);
}

async function runStdio(): Promise<void> {
  const store = createStoreFromEnv();
  const server = createHandoffMcpServer(store);
  const transport = new StdioServerTransport();
  await server.connect(transport);

  const shutdown = async () => {
    await store.close();
    process.exit(0);
  };
  process.on("SIGINT", shutdown);
  process.on("SIGTERM", shutdown);
}

// Only start transport when invoked as entrypoint
const isMain =
  process.argv[1] &&
  (process.argv[1].endsWith("mcp-server.js") ||
    process.argv[1].endsWith("herdr-handoff-mcp"));

if (isMain) {
  const args = process.argv.slice(2);
  const useHttp = args.includes("--http");
  const hostIdx = args.indexOf("--host");
  const portIdx = args.indexOf("--port");
  const host =
    hostIdx !== -1 && args[hostIdx + 1] ? args[hostIdx + 1]! : "127.0.0.1";
  const port =
    portIdx !== -1 && args[portIdx + 1] ? Number(args[portIdx + 1]) : 7421;

  const runner = useHttp ? runHttp(host, port) : runStdio();
  runner.catch((err) => {
    console.error(err instanceof Error ? err.message : String(err));
    process.exit(1);
  });
}
