import { existsSync, readdirSync, statSync } from "node:fs";
import { homedir } from "node:os";
import { basename, join, resolve, sep } from "node:path";
import { type KstackConfigSource, readKstackValue } from "./kstack-config.js";

export interface ProjectEntry {
  name: string;
  path: string;
  source: "nas" | "local" | "hc";
}

export type ProjectRoot = { dir: string; source: "nas" | "local" };

/**
 * Project roots to scan. WORK_PROJECT_ROOTS (colon-separated) replaces the defaults; a root
 * is "nas" when it sits under KSTACK_NAS_CODE_ROOT. Without KSTACK_NAS_CODE_ROOT the NAS
 * root is skipped entirely.
 */
export function projectRoots(src: KstackConfigSource = {}): ProjectRoot[] {
  const env = src.env ?? process.env;
  const nasRoot = readKstackValue("KSTACK_NAS_CODE_ROOT", src);
  const nas = nasRoot ? resolve(nasRoot) : undefined;
  const isNas = (dir: string) => nas !== undefined && (dir === nas || dir.startsWith(nas + sep));
  const roots: ProjectRoot[] = [];
  const envRoots = env.WORK_PROJECT_ROOTS;
  if (envRoots) {
    for (const r of envRoots.split(":").filter(Boolean)) {
      const dir = resolve(r);
      roots.push({ dir, source: isNas(dir) ? "nas" : "local" });
    }
    return roots;
  }
  if (nas) roots.push({ dir: nas, source: "nas" });
  roots.push({ dir: join(homedir(), "Code"), source: "local" });
  return roots;
}

/**
 * Scan known project roots (KSTACK_NAS_CODE_ROOT, ~/Code) for project directories
 * (preferring git repos / non-hidden folders), deduplicated by resolved path.
 */
export function discoverProjects(extraCwds: string[] = []): ProjectEntry[] {
  const byPath = new Map<string, ProjectEntry>();

  for (const { dir, source } of projectRoots()) {
    if (!existsSync(dir)) continue;
    let entries: string[];
    try {
      entries = readdirSync(dir);
    } catch {
      continue;
    }
    for (const name of entries) {
      if (name.startsWith(".")) continue;
      const full = join(dir, name);
      try {
        if (!statSync(full).isDirectory()) continue;
      } catch {
        continue;
      }
      const abs = resolve(full);
      if (!byPath.has(abs)) {
        byPath.set(abs, { name, path: abs, source });
      }
    }
  }

  for (const raw of extraCwds) {
    if (!raw) continue;
    const abs = resolve(raw);
    if (!byPath.has(abs) && existsSync(abs)) {
      try {
        if (statSync(abs).isDirectory()) {
          byPath.set(abs, { name: basename(abs) || abs, path: abs, source: "hc" });
        }
      } catch {
        // ignore
      }
    }
  }

  return [...byPath.values()].sort((a, b) => {
    // Sort NAS projects first, then local, alphabetically within each group
    const rank = { nas: 0, local: 1, hc: 2 } as const;
    if (rank[a.source] !== rank[b.source]) return rank[a.source] - rank[b.source];
    return a.name.localeCompare(b.name);
  });
}

/**
 * Resolve an inline `@project` token against discovered projects.
 * Exact case-insensitive match wins; otherwise unambiguous prefix match.
 */
export function resolveProjectRef(
  ref: string,
  projects: ProjectEntry[],
): ProjectEntry | null {
  const q = ref.trim().toLowerCase();
  if (!q) return null;
  const exact = projects.find((p) => p.name.toLowerCase() === q);
  if (exact) return exact;
  const prefixes = projects.filter((p) => p.name.toLowerCase().startsWith(q));
  if (prefixes.length === 1) return prefixes[0]!;
  return null;
}

export function filterProjects(
  projects: ProjectEntry[],
  query: string,
): ProjectEntry[] {
  const q = query.trim().toLowerCase();
  if (!q) return projects;
  return projects.filter(
    (p) =>
      p.name.toLowerCase().includes(q) || p.path.toLowerCase().includes(q),
  );
}
