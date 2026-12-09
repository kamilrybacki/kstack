import { existsSync, readdirSync, statSync } from "node:fs";
import { homedir } from "node:os";
import { basename, join, resolve } from "node:path";

export interface ProjectEntry {
  name: string;
  path: string;
  source: "nas" | "local" | "hc";
}

function defaultRoots(): Array<{ dir: string; source: "nas" | "local" }> {
  const roots: Array<{ dir: string; source: "nas" | "local" }> = [];
  const envRoots = process.env.WORK_PROJECT_ROOTS;
  if (envRoots) {
    for (const r of envRoots.split(":").filter(Boolean)) {
      roots.push({ dir: resolve(r), source: r.includes("nas") ? "nas" : "local" });
    }
    return roots;
  }
  roots.push({ dir: "/mnt/nas/code", source: "nas" });
  roots.push({ dir: join(homedir(), "Code"), source: "local" });
  return roots;
}

/**
 * Scan known project roots (/mnt/nas/code, ~/Code) for project directories
 * (preferring git repos / non-hidden folders), deduplicated by resolved path.
 */
export function discoverProjects(extraCwds: string[] = []): ProjectEntry[] {
  const byPath = new Map<string, ProjectEntry>();

  for (const { dir, source } of defaultRoots()) {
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
