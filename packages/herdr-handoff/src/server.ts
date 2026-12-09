import { createServer, type IncomingMessage, type Server, type ServerResponse } from "node:http";
import type {
  CommitTurnOutcomeInput,
  CreateThreadInput,
  ImportRunsInput,
  RecordPendingTurnInput,
  ThreadStoreBackend,
  UpdateHandoffDeliveryInput,
} from "./store.js";
import type { ContextHandoffRecord, ProviderKind } from "./types.js";

export interface HttpStoreServerOptions {
  host?: string;
  port?: number;
  /** Optional Bearer token required on all /v1/* endpoints. */
  token?: string;
}

async function readJsonBody(req: IncomingMessage): Promise<unknown> {
  const chunks: Buffer[] = [];
  for await (const chunk of req) {
    chunks.push(typeof chunk === "string" ? Buffer.from(chunk) : chunk);
  }
  const raw = Buffer.concat(chunks).toString("utf8").trim();
  if (!raw) return {};
  return JSON.parse(raw);
}

function sendJson(res: ServerResponse, status: number, body: unknown): void {
  const payload = JSON.stringify(body);
  res.writeHead(status, {
    "content-type": "application/json; charset=utf-8",
    "content-length": Buffer.byteLength(payload),
  });
  res.end(payload);
}

/**
 * Thin HTTP+JSON server exposing `SqliteThreadStore` to remote agents
 * (e.g. from a laptop over Tailscale or SSH tunnel) so only one host owns
 * the SQLite WAL file and concurrent access stays ACID-safe.
 */
export class HttpStoreServer {
  private server: Server | null = null;
  private boundPort = 0;

  constructor(
    private readonly store: ThreadStoreBackend,
    private readonly opts: HttpStoreServerOptions = {},
  ) {}

  get port(): number {
    return this.boundPort;
  }

  get host(): string {
    return this.opts.host ?? "127.0.0.1";
  }

  get url(): string {
    return `http://${this.host}:${this.boundPort}`;
  }

  async start(): Promise<{ host: string; port: number; url: string }> {
    const host = this.opts.host ?? "127.0.0.1";
    const port = this.opts.port ?? 7420;

    this.server = createServer(async (req, res) => {
      try {
        await this.handleRequest(req, res);
      } catch (err) {
        const msg = err instanceof Error ? err.message : String(err);
        const status = /not found/i.test(msg)
          ? 404
          : /already exists/i.test(msg)
            ? 409
            : /invalid/i.test(msg)
              ? 400
              : 500;
        sendJson(res, status, { error: msg });
      }
    });

    await new Promise<void>((resolve, reject) => {
      this.server!.once("error", reject);
      this.server!.listen(port, host, () => {
        const addr = this.server!.address();
        if (addr && typeof addr === "object") {
          this.boundPort = addr.port;
        } else {
          this.boundPort = port;
        }
        resolve();
      });
    });

    return { host, port: this.boundPort, url: this.url };
  }

  async stop(): Promise<void> {
    if (!this.server) return;
    await new Promise<void>((resolve, reject) => {
      this.server!.close((err) => (err ? reject(err) : resolve()));
    });
    this.server = null;
  }

  private isAuthorized(req: IncomingMessage): boolean {
    if (!this.opts.token) return true;
    const auth = req.headers.authorization;
    return auth === `Bearer ${this.opts.token}`;
  }

  private async handleRequest(
    req: IncomingMessage,
    res: ServerResponse,
  ): Promise<void> {
    const url = new URL(req.url ?? "/", `http://${req.headers.host ?? "localhost"}`);
    const pathname = url.pathname;
    const method = req.method ?? "GET";

    if (method === "GET" && pathname === "/health") {
      sendJson(res, 200, { ok: true, service: "herdr-handoff-store" });
      return;
    }

    if (!this.isAuthorized(req)) {
      sendJson(res, 401, { error: "Unauthorized: valid Bearer token required" });
      return;
    }

    // GET /v1/threads/by-cwd?cwd=...
    if (method === "GET" && pathname === "/v1/threads/by-cwd") {
      const cwd = url.searchParams.get("cwd") ?? "";
      const thread = await this.store.findByCwd(cwd);
      sendJson(res, 200, { thread });
      return;
    }

    // GET /v1/threads
    if (method === "GET" && pathname === "/v1/threads") {
      const threads = await this.store.list();
      sendJson(res, 200, { threads });
      return;
    }

    // POST /v1/threads
    if (method === "POST" && pathname === "/v1/threads") {
      const body = (await readJsonBody(req)) as CreateThreadInput;
      const thread = await this.store.create(body);
      sendJson(res, 201, thread);
      return;
    }

    // Match /v1/threads/:id/...
    const match = pathname.match(/^\/v1\/threads\/([^/]+)(\/.*)?$/);
    if (!match) {
      sendJson(res, 404, { error: `Unknown route: ${method} ${pathname}` });
      return;
    }

    const threadId = decodeURIComponent(match[1]!);
    const sub = match[2] ?? "";

    if (method === "GET" && sub === "") {
      const thread = await this.store.load(threadId);
      sendJson(res, 200, thread);
      return;
    }

    if (method === "HEAD" && sub === "") {
      const exists = await this.store.exists(threadId);
      res.writeHead(exists ? 200 : 404);
      res.end();
      return;
    }

    if (method === "GET" && sub === "/next-ordinal") {
      const nextOrdinal = await this.store.getNextRunOrdinal(threadId);
      sendJson(res, 200, { nextOrdinal });
      return;
    }

    if (method === "GET" && sub === "/delta-runs") {
      const after = Number(url.searchParams.get("after") ?? "0");
      const runs = await this.store.getDeltaRuns(threadId, after);
      sendJson(res, 200, { runs });
      return;
    }

    if (method === "GET" && sub === "/unresolved-handoffs") {
      const provider = url.searchParams.get("toProvider") as ProviderKind;
      const handoffs = await this.store.getUnresolvedHandoffs(
        threadId,
        provider,
      );
      sendJson(res, 200, { handoffs });
      return;
    }

    if (method === "POST" && sub === "/pending-handoff") {
      const body = (await readJsonBody(req)) as {
        handoff: ContextHandoffRecord;
      };
      await this.store.recordPendingHandoff(threadId, body.handoff);
      sendJson(res, 200, { ok: true });
      return;
    }

    if (method === "POST" && sub === "/pending-turn") {
      const body = (await readJsonBody(req)) as Omit<
        RecordPendingTurnInput,
        "threadId"
      >;
      await this.store.recordPendingTurn({ ...body, threadId });
      sendJson(res, 200, { ok: true });
      return;
    }

    if (method === "POST" && sub === "/commit-turn") {
      const body = (await readJsonBody(req)) as Omit<
        CommitTurnOutcomeInput,
        "threadId"
      >;
      const thread = await this.store.commitTurnOutcome({ ...body, threadId });
      sendJson(res, 200, thread);
      return;
    }

    if (method === "POST" && sub === "/handoff-delivery") {
      const body = (await readJsonBody(req)) as Omit<
        UpdateHandoffDeliveryInput,
        "threadId"
      >;
      const thread = await this.store.updateHandoffDelivery({
        ...body,
        threadId,
      });
      sendJson(res, 200, thread);
      return;
    }

    if (method === "POST" && sub === "/import-runs") {
      const body = (await readJsonBody(req)) as Omit<
        ImportRunsInput,
        "threadId"
      >;
      const result = await this.store.importRuns({ ...body, threadId });
      sendJson(res, 200, result);
      return;
    }

    if (method === "PATCH" && sub === "/active-provider") {
      const body = (await readJsonBody(req)) as { provider: ProviderKind };
      const thread = await this.store.setActiveProvider(
        threadId,
        body.provider,
      );
      sendJson(res, 200, thread);
      return;
    }

    if (method === "PATCH" && sub === "/hc-terminal") {
      const body = (await readJsonBody(req)) as {
        provider: ProviderKind;
        hcTerminal: string;
      };
      const thread = await this.store.setHcTerminal(
        threadId,
        body.provider,
        body.hcTerminal,
      );
      sendJson(res, 200, thread);
      return;
    }

    if (method === "PATCH" && sub === "/parent") {
      const body = (await readJsonBody(req)) as {
        parentTerminal: string | null;
        parentProvider?: ProviderKind | null;
      };
      const thread = await this.store.setParent(
        threadId,
        body.parentTerminal,
        body.parentProvider,
      );
      sendJson(res, 200, thread);
      return;
    }

    sendJson(res, 404, { error: `Unknown route: ${method} ${pathname}` });
  }
}
