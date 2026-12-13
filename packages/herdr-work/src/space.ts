/** Space resolution for `work dispatch`: pure functions over the herdr-app doc's spaces. */
import { resolve, sep } from "node:path";
import { ORCH_SPACE_ID, type AppSpace } from "./ports.js";

/** The fields of a space the matcher needs; full AppSpace values satisfy it. */
export type SpaceRef = Pick<AppSpace, "id" | "name" | "folder">;

export type SpaceMatchKind = "exact" | "worktree" | "parent";

export interface SpaceMatch<S extends SpaceRef = SpaceRef> {
  space: S;
  kind: SpaceMatchKind;
}

export interface SpaceCandidate {
  id: string;
  name: string;
  folder: string;
}

export class SpaceError extends Error {
  constructor(
    readonly code: "missing_target" | "orchestrator_space" | "unknown_space" | "no_space" | "no_folder",
    message: string,
    readonly candidates: SpaceCandidate[] = [],
  ) {
    super(message);
    this.name = "SpaceError";
  }
}

const isOrch = (s: SpaceRef): boolean => s.id === ORCH_SPACE_ID;
const norm = (p: string): string => resolve(p);
const within = (child: string, parent: string): boolean => child === parent || child.startsWith(parent.endsWith(sep) ? parent : parent + sep);

/**
 * Space for a working directory. Exact folder match wins; otherwise the space with the longest
 * folder that is an ancestor of `cwd`, or whose sibling worktree dir `<folder>-wt` contains it.
 * The orchestrator space and spaces without a folder never match. No fallback: null if none.
 */
export function matchSpace<S extends SpaceRef>(spaces: readonly S[], cwd: string): SpaceMatch<S> | null {
  const dir = norm(cwd);
  const usable = spaces.filter((s) => !isOrch(s) && s.folder);
  const exact = usable.find((s) => norm(s.folder) === dir);
  if (exact) return { space: exact, kind: "exact" };
  let best: { match: SpaceMatch<S>; len: number } | null = null;
  for (const space of usable) {
    const folder = norm(space.folder);
    const kind: SpaceMatchKind | null = within(dir, folder) ? "parent" : within(dir, `${folder}-wt`) ? "worktree" : null;
    if (kind && (!best || folder.length > best.len)) best = { match: { space, kind }, len: folder.length };
  }
  return best?.match ?? null;
}

export function candidatesOf(spaces: readonly SpaceRef[]): SpaceCandidate[] {
  return spaces.filter((s) => !isOrch(s)).map((s) => ({ id: s.id, name: s.name, folder: s.folder }));
}

/** Resolve `--space <id|name>` and/or `--cwd <dir>` to a space and the directory to launch in. */
export function resolveTargetSpace<S extends SpaceRef>(
  spaces: readonly S[],
  a: { space?: string; cwd?: string },
): { space: S; cwd: string } {
  const candidates = candidatesOf(spaces);
  if (a.space) {
    const want = a.space.trim();
    const hit = spaces.find((s) => s.id === want) ?? spaces.find((s) => s.name.toLowerCase() === want.toLowerCase());
    if (!hit) throw new SpaceError("unknown_space", `no space with id or name "${want}"`, candidates);
    if (isOrch(hit)) throw new SpaceError("orchestrator_space", "agents are never placed in the orchestrator space", candidates);
    const cwd = a.cwd ?? hit.folder;
    if (!cwd) throw new SpaceError("no_folder", `space ${hit.id} has no folder; pass --cwd`, candidates);
    return { space: hit, cwd };
  }
  if (a.cwd) {
    const m = matchSpace(spaces, a.cwd);
    if (!m) throw new SpaceError("no_space", `no space matches ${a.cwd}`, candidates);
    return { space: m.space, cwd: a.cwd };
  }
  throw new SpaceError("missing_target", "pass --space <id|name> or --cwd <dir>", candidates);
}
