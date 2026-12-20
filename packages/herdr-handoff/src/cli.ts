#!/usr/bin/env node
import { fileURLToPath } from "node:url";
import { ClaudeCodeAdapter } from "./adapters/claude.js";
import { CodexCliAdapter } from "./adapters/codex.js";
import { discoverOtherNativeSessions } from "./auto-discover.js";
import {
  AutoTakeoverEngine,
  buildHookSnippets,
  type HookPayload,
} from "./auto-takeover.js";
import { HcBridge } from "./hc-bridge.js";
import { HttpThreadStore } from "./http-store.js";
import {
  ContextHandoffDeliveryUncertainError,
  HandoffOrchestrator,
} from "./orchestrator.js";
import { PostgresThreadStore } from "./postgres-store.js";
import { HttpStoreServer } from "./server.js";
import {
  parseDeadlineMs,
  SplicedockHookClient,
} from "./splicedock-client.js";
import { SqliteThreadStore } from "./sqlite-store.js";
import { defaultStateDir, type ThreadStoreBackend } from "./store.js";
import {
  assertValidProvider,
  DEFAULT_HISTORY_BUDGET,
  type HistoryBudget,
  type ProviderKind,
} from "./types.js";

/** Extra time past the deadline before the process-level safety net exits the hook. */
const HOOK_KILL_GRACE_MS = 500;

function parseArgs(argv: string[]): {
  positionals: string[];
  flags: Record<string, string | boolean>;
} {
  const positionals: string[] = [];
  const flags: Record<string, string | boolean> = {};
  for (let i = 0; i < argv.length; i++) {
    const arg = argv[i]!;
    if (arg.startsWith("--")) {
      const eqIdx = arg.indexOf("=");
      if (eqIdx !== -1) {
        flags[arg.slice(2, eqIdx)] = arg.slice(eqIdx + 1);
      } else {
        const key = arg.slice(2);
        const next = argv[i + 1];
        if (next && !next.startsWith("--")) {
          flags[key] = next;
          i++;
        } else {
          flags[key] = true;
        }
      }
    } else {
      positionals.push(arg);
    }
  }
  return { positionals, flags };
}

function asProvider(val: unknown): ProviderKind {
  if (typeof val !== "string" || !val.trim()) {
    throw new Error(
      `Invalid provider "${String(val)}". Expected an agent name (e.g. claude, codex, agy, pi, opencode).`,
    );
  }
  return assertValidProvider(val);
}

function printHelp(): void {
  console.log(`herdr-handoff — Claude Code <-> Codex logical thread & handoff layer above hc

Usage:
  herdr-handoff init [--cwd <dir>] [--provider claude|codex] [--id <threadId>]
  herdr-handoff send <threadId> "<prompt>" [--provider claude|codex] [--max-chars N] [--timeout-ms N]
  herdr-handoff switch <threadId> --to claude|codex [--prompt "<prompt>"] [--open-hc] [--max-chars N]
  herdr-handoff sync <threadId> --provider claude|codex --log <jsonlPath> [--session-id <id>] [--hc-terminal <t>]
  herdr-handoff status <threadId> [--json]
  herdr-handoff list [--json]
  herdr-handoff open <threadId> [--provider claude|codex] [--name <terminalName>]
  herdr-handoff resolve <threadId> <handoffId> --as delivered|unsent
  herdr-handoff takeover --to <agent> [--cwd <dir>] [--prompt "<prompt>"] [--open-hc]
  herdr-handoff hook --provider <agent> --event prompt|stop [--splicedock] [--deadline-ms N]
  herdr-handoff prompt-context --provider <agent> [--cwd <dir>] [--session-id <id>]
  herdr-handoff record-turn --provider <agent> --prompt "<p>" --response "<r>" [--cwd <dir>] [--session-id <id>]
  herdr-handoff hooks-config
  herdr-handoff serve [--host 127.0.0.1] [--port 7420] [--token <secret>]

Storage backends (selected in priority order):
  --database-url <postgres://...>  PostgreSQL (recommended for homelab host + laptop)
  --pg-schema <name>               PostgreSQL schema (default: herdr_handoff)
  --url <http://host:port>         Remote HTTP store server
  --token <secret>                 Bearer token for remote HTTP store
  --state-dir <dir>                Local SQLite WAL fallback

Environment:
  HERDR_HANDOFF_DATABASE_URL PostgreSQL connection string (primary multi-host store)
  HERDR_HANDOFF_PG_SCHEMA    PostgreSQL schema name (default: herdr_handoff)
  HERDR_HANDOFF_STATE_DIR    Local SQLite directory (default: ~/.local/state/herdr-handoff)
  HERDR_HANDOFF_URL          Remote HTTP store URL (optional)
  HERDR_HANDOFF_TOKEN        Bearer token for HTTP store server/client
  HERDR_HANDOFF_HC           Path to hc binary (default: ~/.local/bin/hc or hc)
  HERDR_HANDOFF_CLAUDE_BIN   Path to claude binary (default: ~/.local/bin/claude or claude)
  HERDR_HANDOFF_CODEX_BIN    Path to codex binary (default: ~/.local/bin/codex or codex)
  HERDR_HANDOFF_HOOK_DEADLINE_MS  Overall budget of a --splicedock hook run (default: 3500)
`);
}

function createStore(flags: Record<string, string | boolean>): ThreadStoreBackend {
  const databaseUrl =
    typeof flags["database-url"] === "string"
      ? flags["database-url"]
      : process.env.HERDR_HANDOFF_DATABASE_URL;
  if (databaseUrl) {
    const schema =
      typeof flags["pg-schema"] === "string"
        ? flags["pg-schema"]
        : process.env.HERDR_HANDOFF_PG_SCHEMA;
    return new PostgresThreadStore({ connectionString: databaseUrl, schema });
  }

  const remoteUrl =
    typeof flags.url === "string"
      ? flags.url
      : process.env.HERDR_HANDOFF_URL;
  const token =
    typeof flags.token === "string"
      ? flags.token
      : process.env.HERDR_HANDOFF_TOKEN;

  if (remoteUrl) {
    return new HttpThreadStore({ baseUrl: remoteUrl, token });
  }

  const stateDir =
    typeof flags["state-dir"] === "string"
      ? flags["state-dir"]
      : defaultStateDir();
  return new SqliteThreadStore(stateDir);
}

async function main(): Promise<void> {
  const { positionals, flags } = parseArgs(process.argv.slice(2));
  const cmd = positionals[0];

  if (!cmd || cmd === "help" || flags.help) {
    printHelp();
    return;
  }

  if (cmd === "hooks-config") {
    const cliPath = fileURLToPath(import.meta.url);
    console.log(JSON.stringify(buildHookSnippets(cliPath), null, 2));
    return;
  }

  // Fast path: `--splicedock` hook talks directly to Splicedock MCP without opening local SQLite/Postgres
  if (cmd === "hook" && flags.splicedock) {
    const provider = asProvider(flags.provider);
    const event = flags.event === "stop" ? "stop" : "prompt";

    // One wall-clock budget for the whole invocation, started before stdin is read.
    const deadlineMs = parseDeadlineMs(
      flags["deadline-ms"],
      parseDeadlineMs(process.env.HERDR_HANDOFF_HOOK_DEADLINE_MS),
    );
    const deadlineAt = Date.now() + deadlineMs;
    // Hard safety net: if anything (stalled stdin, blocked event loop work, a stuck socket)
    // outlives deadline + grace, exit 0 ourselves so the harness never has to kill the hook.
    const safetyNet = setTimeout(() => {
      if (provider === "agy") process.stdout.write("{}\n");
      process.exit(0);
    }, deadlineMs + HOOK_KILL_GRACE_MS);
    safetyNet.unref();

    let rawStdin = "";
    if (!process.stdin.isTTY) {
      const chunks: Buffer[] = [];
      for await (const chunk of process.stdin) {
        chunks.push(typeof chunk === "string" ? Buffer.from(chunk) : chunk);
      }
      rawStdin = Buffer.concat(chunks).toString("utf8").trim();
    }
    let payload: HookPayload = {};
    if (rawStdin) {
      try {
        payload = JSON.parse(rawStdin) as HookPayload;
      } catch {
        payload = {};
      }
    }
    if (typeof flags.cwd === "string") payload.cwd = flags.cwd;
    if (typeof flags["session-id"] === "string") {
      payload.session_id = flags["session-id"];
    }
    if (typeof flags.transcript === "string") {
      payload.transcript_path = flags.transcript;
    }

    try {
      const client = new SplicedockHookClient({
        deadlineAt,
        url:
          typeof flags["splicedock-url"] === "string"
            ? flags["splicedock-url"]
            : undefined,
        stateDir:
          typeof flags["state-dir"] === "string"
            ? flags["state-dir"]
            : undefined,
        threadIdOverride:
          typeof flags.thread === "string" ? flags.thread : undefined,
      });

      if (event === "stop") {
        const stopRes = await client.handleStop(provider, payload);
        if (provider === "agy") {
          console.log("{}");
        } else if (flags.json) {
          console.log(JSON.stringify(stopRes));
        }
        return;
      }

      const promptRes = await client.handlePromptSubmit(provider, payload);
      if (provider === "agy") {
        if (promptRes.injected && promptRes.additionalContext) {
          console.log(
            JSON.stringify({
              injectSteps: [
                {
                  systemMessage: {
                    systemMessage: promptRes.additionalContext,
                  },
                },
              ],
            }),
          );
        } else {
          console.log("{}");
        }
      } else if (promptRes.injected && promptRes.additionalContext) {
        console.log(
          JSON.stringify({
            hookSpecificOutput: {
              hookEventName: "UserPromptSubmit",
              additionalContext: promptRes.additionalContext,
            },
          }),
        );
      } else if (flags.json) {
        console.log(JSON.stringify(promptRes));
      }
    } catch (err) {
      // Fail open so hooks NEVER block prompts
      if (provider === "agy") {
        console.log("{}");
      }
      console.error(
        `[herdr-handoff hook --splicedock] non-fatal error: ${err instanceof Error ? err.message : String(err)}`,
      );
    }
    return;
  }

  if (cmd === "serve") {
    const stateDir =
      typeof flags["state-dir"] === "string"
        ? flags["state-dir"]
        : defaultStateDir();
    const host = typeof flags.host === "string" ? flags.host : "127.0.0.1";
    const port = typeof flags.port === "string" ? Number(flags.port) : 7420;
    const token =
      typeof flags.token === "string"
        ? flags.token
        : process.env.HERDR_HANDOFF_TOKEN;

    if (host !== "127.0.0.1" && host !== "localhost" && !token) {
      console.warn(
        `WARNING: Binding to ${host} without --token / HERDR_HANDOFF_TOKEN. Set a token when exposing beyond localhost.`,
      );
    }

    const sqlite = new SqliteThreadStore(stateDir);
    const server = new HttpStoreServer(sqlite, { host, port, token });
    const info = await server.start();
    console.log(
      `herdr-handoff store server listening on ${info.url} (db: ${sqlite.dbPath}, auth: ${token ? "bearer" : "none"})`,
    );

    const shutdown = async () => {
      await server.stop();
      sqlite.close();
      process.exit(0);
    };
    process.on("SIGINT", shutdown);
    process.on("SIGTERM", shutdown);
    return;
  }

  const store = createStore(flags);
  try {
    const orchestrator = new HandoffOrchestrator(store, [
      new ClaudeCodeAdapter(),
      new CodexCliAdapter(),
    ]);

    if (cmd === "init") {
      const cwd = typeof flags.cwd === "string" ? flags.cwd : process.cwd();
      const provider =
        typeof flags.provider === "string"
          ? asProvider(flags.provider)
          : "claude";
      const id = typeof flags.id === "string" ? flags.id : undefined;
      const thread = await store.create({ id, cwd, initialProvider: provider });
      if (flags.json) {
        console.log(JSON.stringify(thread, null, 2));
      } else {
        console.log(`Created thread ${thread.id}`);
        console.log(`  cwd:      ${thread.cwd}`);
        if (thread.gitBranch) console.log(`  branch:   ${thread.gitBranch}`);
        console.log(`  provider: ${thread.activeProvider}`);
      }
      return;
    }

    if (cmd === "list") {
      const threads = await store.list();
      if (flags.json) {
        console.log(JSON.stringify(threads, null, 2));
        return;
      }
      if (threads.length === 0) {
        console.log("No threads yet.");
        return;
      }
      for (const t of threads) {
        console.log(
          `${t.id}  active=${t.activeProvider}  runs=${t.runCount}  cwd=${t.cwd}`,
        );
      }
      return;
    }

    if (cmd === "status") {
      const threadId = positionals[1];
      if (!threadId) throw new Error("Usage: herdr-handoff status <threadId>");
      const thread = await store.load(threadId);
      if (flags.json) {
        console.log(JSON.stringify(thread, null, 2));
        return;
      }
      console.log(`Thread: ${thread.id}`);
      console.log(`  cwd:            ${thread.cwd}`);
      if (thread.gitBranch) console.log(`  git branch:     ${thread.gitBranch}`);
      console.log(`  active:         ${thread.activeProvider}`);
      console.log(`  runs:           ${thread.runs.length}`);
      for (const [p, s] of Object.entries(thread.sessions)) {
        console.log(
          `  session[${p}]: native=${s.nativeSessionId ?? "-"} delivered_up_to=${s.deliveredUpToOrdinal} last_run=${s.lastCompletedRunOrdinal} hc=${s.hcTerminal ?? "-"}`,
        );
      }
      if (thread.handoffs.length > 0) {
        console.log(`  handoffs (${thread.handoffs.length}):`);
        for (const h of thread.handoffs) {
          console.log(
            `    - ${h.id} ${h.fromProviders.join(",")}->${h.toProvider} runs=${h.coveredRunOrdinals.from}..${h.coveredRunOrdinals.to} strategy=${h.strategy} status=${h.delivery.status}`,
          );
        }
      }
      return;
    }

    if (cmd === "send" || cmd === "switch") {
      const threadId = positionals[1];
      if (!threadId) {
        throw new Error(
          cmd === "send"
            ? 'Usage: herdr-handoff send <threadId> "<prompt>"'
            : 'Usage: herdr-handoff switch <threadId> --to claude|codex [--prompt "<prompt>"]',
        );
      }

      const targetProvider =
        cmd === "switch"
          ? asProvider(flags.to ?? flags.provider)
          : typeof flags.provider === "string"
            ? asProvider(flags.provider)
            : undefined;

      const prompt =
        typeof flags.prompt === "string"
          ? flags.prompt
          : positionals.slice(2).join(" ");

      if (cmd === "switch" && !prompt.trim()) {
        const thread = await store.setActiveProvider(threadId, targetProvider!);
        console.log(
          `Switched active provider of ${thread.id} to ${targetProvider} (handoff will be delivered on next send).`,
        );
        if (flags["open-hc"]) {
          const hc = new HcBridge();
          const opened = hc.openInteractiveTerminal({
            thread,
            provider: targetProvider!,
          });
          await store.setHcTerminal(thread.id, targetProvider!, opened.address);
          console.log(
            `Opened hc terminal ${opened.address} (${opened.command.join(" ")})`,
          );
        }
        return;
      }

      if (!prompt.trim()) {
        throw new Error("Prompt is required.");
      }

      const budget: HistoryBudget = {
        ...DEFAULT_HISTORY_BUDGET,
        ...(typeof flags["max-chars"] === "string"
          ? { maxChars: Number(flags["max-chars"]) }
          : {}),
      };
      const timeoutMs =
        typeof flags["timeout-ms"] === "string"
          ? Number(flags["timeout-ms"])
          : undefined;

      const res = await orchestrator.sendTurn({
        threadId,
        provider: targetProvider,
        prompt,
        budget,
        timeoutMs,
      });

      if (flags["open-hc"]) {
        const hc = new HcBridge();
        const opened = hc.openInteractiveTerminal({
          thread: res.thread,
          provider: res.run.provider,
        });
        await store.setHcTerminal(
          res.thread.id,
          res.run.provider,
          opened.address,
        );
      }

      if (flags.json) {
        console.log(JSON.stringify(res, null, 2));
        return;
      }

      console.log(
        `[thread=${res.thread.id} run=#${res.run.ordinal} provider=${res.run.provider} status=${res.run.status} native=${res.run.nativeSessionId ?? "-"}]`,
      );
      if (res.handoff) {
        console.log(
          `[handoff=${res.handoff.id} strategy=${res.handoff.strategy} covered=${res.handoff.coveredRunOrdinals.from}..${res.handoff.coveredRunOrdinals.to} delivery=${res.handoff.delivery.status}]`,
        );
      }
      const assistantItems = res.run.items.filter(
        (i) => i.kind === "assistant_message",
      );
      if (assistantItems.length > 0) {
        console.log("");
        console.log(assistantItems.map((i) => i.text).join("\n\n"));
      } else if (res.run.error) {
        console.error(`Error: ${res.run.error}`);
        process.exitCode = 1;
      }
      return;
    }

    if (cmd === "sync") {
      const threadId = positionals[1];
      if (
        !threadId ||
        typeof flags.provider !== "string" ||
        typeof flags.log !== "string"
      ) {
        throw new Error(
          "Usage: herdr-handoff sync <threadId> --provider claude|codex --log <jsonlPath>",
        );
      }
      const res = await orchestrator.syncFromNativeLog({
        threadId,
        provider: asProvider(flags.provider),
        logPath: flags.log,
        nativeSessionId:
          typeof flags["session-id"] === "string"
            ? flags["session-id"]
            : undefined,
        hcTerminal:
          typeof flags["hc-terminal"] === "string"
            ? flags["hc-terminal"]
            : undefined,
      });
      console.log(
        `Synced ${res.importedRuns} run(s) from ${flags.log} into thread ${res.thread.id}.`,
      );
      return;
    }

    if (cmd === "open") {
      const threadId = positionals[1];
      if (!threadId) throw new Error("Usage: herdr-handoff open <threadId>");
      const thread = await store.load(threadId);
      const provider =
        typeof flags.provider === "string"
          ? asProvider(flags.provider)
          : thread.activeProvider;
      const hc = new HcBridge();
      const opened = hc.openInteractiveTerminal({
        thread,
        provider,
        terminalName: typeof flags.name === "string" ? flags.name : undefined,
      });
      await store.setHcTerminal(thread.id, provider, opened.address);
      console.log(
        `Opened hc terminal ${opened.address} for ${thread.id} (${provider}) in ${thread.cwd}`,
      );
      return;
    }

    if (cmd === "hook") {
      const provider = asProvider(flags.provider);
      const event = flags.event === "stop" ? "stop" : "prompt";
      let rawStdin = "";
      if (!process.stdin.isTTY) {
        const chunks: Buffer[] = [];
        for await (const chunk of process.stdin) {
          chunks.push(typeof chunk === "string" ? Buffer.from(chunk) : chunk);
        }
        rawStdin = Buffer.concat(chunks).toString("utf8").trim();
      }
      let payload: HookPayload = {};
      if (rawStdin) {
        try {
          payload = JSON.parse(rawStdin) as HookPayload;
        } catch {
          payload = {};
        }
      }
      if (typeof flags.cwd === "string") payload.cwd = flags.cwd;
      if (typeof flags["session-id"] === "string") {
        payload.session_id = flags["session-id"];
      }
      if (typeof flags.transcript === "string") {
        payload.transcript_path = flags.transcript;
      }

      const engine = new AutoTakeoverEngine(store, {
        threadIdOverride:
          typeof flags.thread === "string" ? flags.thread : undefined,
      });

      try {
        if (event === "stop") {
          const stopRes = await engine.handleStop(provider, payload);
          if (flags.json) console.log(JSON.stringify(stopRes));
          return;
        }

        const promptRes = await engine.handlePromptSubmit(provider, payload);
        if (promptRes.injected && promptRes.additionalContext) {
          console.log(
            JSON.stringify({
              hookSpecificOutput: {
                hookEventName: "UserPromptSubmit",
                additionalContext: promptRes.additionalContext,
              },
            }),
          );
        } else if (flags.json) {
          console.log(JSON.stringify(promptRes));
        }
      } catch (err) {
        // Fail open so hooks NEVER block Claude Code or Codex prompts
        console.error(
          `[herdr-handoff hook] non-fatal error: ${err instanceof Error ? err.message : String(err)}`,
        );
      }
      return;
    }

    if (cmd === "prompt-context") {
      const provider = asProvider(flags.provider ?? flags.to);
      const cwd = typeof flags.cwd === "string" ? flags.cwd : process.cwd();
      const engine = new AutoTakeoverEngine(store, {
        threadIdOverride:
          typeof flags.thread === "string" ? flags.thread : undefined,
      });
      const res = await engine.handlePromptSubmit(provider, {
        cwd,
        session_id:
          typeof flags["session-id"] === "string"
            ? flags["session-id"]
            : undefined,
      });
      if (flags.json) {
        console.log(JSON.stringify(res, null, 2));
      } else if (res.injected && res.additionalContext) {
        console.log(res.additionalContext);
      }
      return;
    }

    if (cmd === "record-turn") {
      const provider = asProvider(flags.provider);
      const cwd = typeof flags.cwd === "string" ? flags.cwd : process.cwd();
      const prompt = typeof flags.prompt === "string" ? flags.prompt : "";
      const response =
        typeof flags.response === "string" ? flags.response : "";
      if (!prompt.trim()) {
        throw new Error(
          'Usage: herdr-handoff record-turn --provider <agent> --prompt "<p>" --response "<r>" [--cwd <dir>]',
        );
      }
      const engine = new AutoTakeoverEngine(store, {
        threadIdOverride:
          typeof flags.thread === "string" ? flags.thread : undefined,
      });
      const res = await engine.recordCompletedTurn({
        provider,
        cwd,
        prompt,
        response,
        nativeSessionId:
          typeof flags["session-id"] === "string"
            ? flags["session-id"]
            : undefined,
      });
      if (flags.json) {
        console.log(JSON.stringify(res, null, 2));
      } else {
        console.log(
          `Recorded run #${res.runOrdinal} for ${provider} in thread ${res.thread.id} (confirmed handoffs: ${res.confirmedHandoffs}).`,
        );
      }
      return;
    }

    if (cmd === "takeover") {
      const toProvider = asProvider(flags.to ?? flags.provider);
      const cwd = typeof flags.cwd === "string" ? flags.cwd : process.cwd();
      const engine = new AutoTakeoverEngine(store, {
        threadIdOverride:
          typeof flags.thread === "string" ? flags.thread : undefined,
      });
      let thread = await engine.resolveOrCreateThread(cwd, toProvider);
      let syncedTotal = 0;
      for (const disc of discoverOtherNativeSessions(toProvider, thread.cwd)) {
        const synced = await engine.syncProviderFromDisk({
          thread,
          provider: disc.provider,
          explicitLogPath: disc.logPath,
          explicitSessionId: disc.nativeSessionId,
        });
        thread = synced.thread;
        syncedTotal += synced.importedRuns;
      }

      const prompt =
        typeof flags.prompt === "string"
          ? flags.prompt
          : positionals.slice(1).join(" ");

      if (!prompt.trim()) {
        await store.setActiveProvider(thread.id, toProvider);
        console.log(
          `Prepared automatic takeover for thread ${thread.id} (-> ${toProvider}, synced ${syncedTotal} new run(s)).`,
        );
        if (flags["open-hc"]) {
          const hc = new HcBridge();
          const opened = hc.openInteractiveTerminal({
            thread,
            provider: toProvider,
          });
          await store.setHcTerminal(thread.id, toProvider, opened.address);
          console.log(
            `Opened hc terminal ${opened.address} (${opened.command.join(" ")})`,
          );
        }
        return;
      }

      const budget: HistoryBudget = {
        ...DEFAULT_HISTORY_BUDGET,
        ...(typeof flags["max-chars"] === "string"
          ? { maxChars: Number(flags["max-chars"]) }
          : {}),
      };
      const timeoutMs =
        typeof flags["timeout-ms"] === "string"
          ? Number(flags["timeout-ms"])
          : undefined;

      const res = await orchestrator.sendTurn({
        threadId: thread.id,
        provider: toProvider,
        prompt,
        budget,
        timeoutMs,
      });

      if (flags.json) {
        console.log(JSON.stringify(res, null, 2));
        return;
      }

      console.log(
        `[takeover thread=${res.thread.id} synced=${syncedTotal} run=#${res.run.ordinal} provider=${res.run.provider} status=${res.run.status}]`,
      );
      if (res.handoff) {
        console.log(
          `[handoff=${res.handoff.id} strategy=${res.handoff.strategy} covered=${res.handoff.coveredRunOrdinals.from}..${res.handoff.coveredRunOrdinals.to} delivery=${res.handoff.delivery.status}]`,
        );
      }
      const assistantItems = res.run.items.filter(
        (i) => i.kind === "assistant_message",
      );
      if (assistantItems.length > 0) {
        console.log("");
        console.log(assistantItems.map((i) => i.text).join("\n\n"));
      }
      return;
    }

    if (cmd === "resolve") {
      const threadId = positionals[1];
      const handoffId = positionals[2];
      const asVal = flags.as;
      if (
        !threadId ||
        !handoffId ||
        (asVal !== "delivered" && asVal !== "unsent")
      ) {
        throw new Error(
          "Usage: herdr-handoff resolve <threadId> <handoffId> --as delivered|unsent",
        );
      }
      const thread = await orchestrator.resolveHandoff({
        threadId,
        handoffId,
        resolution: asVal,
      });
      console.log(`Resolved handoff ${handoffId} in ${thread.id} as ${asVal}.`);
      return;
    }

    throw new Error(`Unknown command: ${cmd}. Run 'herdr-handoff help'.`);
  } finally {
    await store.close();
  }
}

main().catch((err) => {
  if (err instanceof ContextHandoffDeliveryUncertainError) {
    console.error(`UNCERTAIN DELIVERY: ${err.message}`);
    process.exit(2);
  }
  console.error(err instanceof Error ? err.message : String(err));
  process.exit(1);
});
