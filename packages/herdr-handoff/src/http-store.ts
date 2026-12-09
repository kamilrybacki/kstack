import type {
  CommitTurnOutcomeInput,
  CreateThreadInput,
  ImportRunsInput,
  RecordPendingTurnInput,
  ThreadStoreBackend,
  ThreadSummary,
  UpdateHandoffDeliveryInput,
} from "./store.js";
import type {
  ContextHandoffRecord,
  HandoffThread,
  ProviderKind,
  ThreadRun,
} from "./types.js";

export interface HttpThreadStoreOptions {
  baseUrl: string;
  token?: string;
}

/**
 * Remote HTTP+JSON client implementing `ThreadStoreBackend`.
 * Lets agents on a laptop (or another machine) share the exact same SQLite WAL
 * thread store hosted on homelab host via `herdr-handoff serve`.
 */
export class HttpThreadStore implements ThreadStoreBackend {
  private readonly baseUrl: string;
  private readonly token?: string;

  constructor(opts: HttpThreadStoreOptions) {
    this.baseUrl = opts.baseUrl.replace(/\/+$/, "");
    this.token = opts.token;
  }

  close(): void {
    // stateless HTTP client
  }

  private headers(): Record<string, string> {
    return {
      "content-type": "application/json",
      ...(this.token ? { authorization: `Bearer ${this.token}` } : {}),
    };
  }

  private async request<T>(
    method: string,
    path: string,
    body?: unknown,
  ): Promise<T> {
    const res = await fetch(`${this.baseUrl}${path}`, {
      method,
      headers: this.headers(),
      ...(body !== undefined ? { body: JSON.stringify(body) } : {}),
    });
    const text = await res.text();
    const parsed = text ? (JSON.parse(text) as Record<string, unknown>) : {};
    if (!res.ok) {
      const msg =
        typeof parsed.error === "string"
          ? parsed.error
          : `HTTP ${res.status} on ${method} ${path}`;
      throw new Error(msg);
    }
    return parsed as T;
  }

  async create(input: CreateThreadInput): Promise<HandoffThread> {
    return this.request<HandoffThread>("POST", "/v1/threads", input);
  }

  async load(threadId: string): Promise<HandoffThread> {
    return this.request<HandoffThread>(
      "GET",
      `/v1/threads/${encodeURIComponent(threadId)}`,
    );
  }

  async findByCwd(cwd: string): Promise<HandoffThread | null> {
    const data = await this.request<{ thread: HandoffThread | null }>(
      "GET",
      `/v1/threads/by-cwd?cwd=${encodeURIComponent(cwd)}`,
    );
    return data.thread;
  }

  async exists(threadId: string): Promise<boolean> {
    const res = await fetch(
      `${this.baseUrl}/v1/threads/${encodeURIComponent(threadId)}`,
      { method: "HEAD", headers: this.headers() },
    );
    return res.ok;
  }

  async list(): Promise<ThreadSummary[]> {
    const data = await this.request<{ threads: ThreadSummary[] }>(
      "GET",
      "/v1/threads",
    );
    return data.threads;
  }

  async getNextRunOrdinal(threadId: string): Promise<number> {
    const data = await this.request<{ nextOrdinal: number }>(
      "GET",
      `/v1/threads/${encodeURIComponent(threadId)}/next-ordinal`,
    );
    return data.nextOrdinal;
  }

  async getDeltaRuns(
    threadId: string,
    afterOrdinal: number,
  ): Promise<ThreadRun[]> {
    const data = await this.request<{ runs: ThreadRun[] }>(
      "GET",
      `/v1/threads/${encodeURIComponent(threadId)}/delta-runs?after=${afterOrdinal}`,
    );
    return data.runs;
  }

  async getUnresolvedHandoffs(
    threadId: string,
    toProvider: ProviderKind,
  ): Promise<ContextHandoffRecord[]> {
    const data = await this.request<{ handoffs: ContextHandoffRecord[] }>(
      "GET",
      `/v1/threads/${encodeURIComponent(threadId)}/unresolved-handoffs?toProvider=${encodeURIComponent(toProvider)}`,
    );
    return data.handoffs;
  }

  async recordPendingHandoff(
    threadId: string,
    handoff: ContextHandoffRecord,
  ): Promise<void> {
    await this.request(
      "POST",
      `/v1/threads/${encodeURIComponent(threadId)}/pending-handoff`,
      { handoff },
    );
  }

  async recordPendingTurn(input: RecordPendingTurnInput): Promise<void> {
    const { threadId, ...rest } = input;
    await this.request(
      "POST",
      `/v1/threads/${encodeURIComponent(threadId)}/pending-turn`,
      rest,
    );
  }

  async commitTurnOutcome(
    input: CommitTurnOutcomeInput,
  ): Promise<HandoffThread> {
    const { threadId, ...rest } = input;
    return this.request<HandoffThread>(
      "POST",
      `/v1/threads/${encodeURIComponent(threadId)}/commit-turn`,
      rest,
    );
  }

  async updateHandoffDelivery(
    input: UpdateHandoffDeliveryInput,
  ): Promise<HandoffThread> {
    const { threadId, ...rest } = input;
    return this.request<HandoffThread>(
      "POST",
      `/v1/threads/${encodeURIComponent(threadId)}/handoff-delivery`,
      rest,
    );
  }

  async importRuns(
    input: ImportRunsInput,
  ): Promise<{ thread: HandoffThread; importedRuns: number }> {
    const { threadId, ...rest } = input;
    return this.request<{ thread: HandoffThread; importedRuns: number }>(
      "POST",
      `/v1/threads/${encodeURIComponent(threadId)}/import-runs`,
      rest,
    );
  }

  async setActiveProvider(
    threadId: string,
    provider: ProviderKind,
  ): Promise<HandoffThread> {
    return this.request<HandoffThread>(
      "PATCH",
      `/v1/threads/${encodeURIComponent(threadId)}/active-provider`,
      { provider },
    );
  }

  async setHcTerminal(
    threadId: string,
    provider: ProviderKind,
    hcTerminal: string,
  ): Promise<HandoffThread> {
    return this.request<HandoffThread>(
      "PATCH",
      `/v1/threads/${encodeURIComponent(threadId)}/hc-terminal`,
      { provider, hcTerminal },
    );
  }

  async setParent(
    threadId: string,
    parentTerminal: string | null,
    parentProvider?: ProviderKind | null,
  ): Promise<HandoffThread> {
    return this.request<HandoffThread>(
      "PATCH",
      `/v1/threads/${encodeURIComponent(threadId)}/parent`,
      { parentTerminal, parentProvider: parentProvider ?? null },
    );
  }
}
