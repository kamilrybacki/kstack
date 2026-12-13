/** `work snapshot`: read-only JSON view of herdr spaces and the terminals in them. */
import { ORCH_SPACE_ID, type AppSpace, type TermInfo } from "./ports.js";

export interface SnapshotTerminal {
  address: string;
  name: string | null;
  agent: string | null;
  status: string | null;
  turn: number;
  cwd: string | null;
  parent: string | null;
}

export interface SnapshotSpace {
  id: string;
  name: string;
  folder: string;
  /** True for the orchestrator space: where the orchestrator lives, never a dispatch target. */
  orchestrator: boolean;
  tabs: string[];
  terminals: SnapshotTerminal[];
}

export interface Snapshot {
  spaces: SnapshotSpace[];
  /** Live terminals that are in no space. */
  unplaced: SnapshotTerminal[];
}

function terminalsIn(node: unknown, out: string[]): void {
  if (!node || typeof node !== "object") return;
  const n = node as { content?: { terminal?: unknown }; children?: unknown; root?: unknown };
  if (typeof n.content?.terminal === "string") out.push(n.content.terminal);
  if (Array.isArray(n.children)) for (const c of n.children) terminalsIn(c, out);
  if (n.root) terminalsIn(n.root, out);
}

const view = (t: TermInfo): SnapshotTerminal => ({
  address: t.address,
  name: t.name,
  agent: t.agent,
  status: t.status,
  turn: t.turn,
  cwd: t.cwd,
  parent: t.parent,
});

export function buildSnapshot(spaces: readonly AppSpace[], terms: readonly TermInfo[]): Snapshot {
  const live = new Map(terms.filter((t) => t.state === "live").map((t) => [t.address, t]));
  const placed = new Set<string>();
  const outSpaces = spaces.map((s): SnapshotSpace => {
    const addrs: string[] = [];
    for (const tab of s.tabs ?? []) terminalsIn(tab, addrs);
    const terminals: SnapshotTerminal[] = [];
    for (const a of new Set(addrs)) {
      const t = live.get(a);
      if (!t) continue;
      placed.add(a);
      terminals.push(view(t));
    }
    return {
      id: s.id,
      name: s.name,
      folder: s.folder,
      orchestrator: s.id === ORCH_SPACE_ID,
      tabs: (s.tabs ?? []).map((t) => t.name),
      terminals,
    };
  });
  return { spaces: outSpaces, unplaced: [...live.values()].filter((t) => !placed.has(t.address)).map(view) };
}
