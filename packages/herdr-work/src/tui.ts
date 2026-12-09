import { existsSync, statSync } from "node:fs";
import { basename, resolve } from "node:path";
import {
  decodeDescription,
  loadPreferredProvider,
  normalizeProvider,
  ORCH_LABEL,
  savePreferredProvider,
  SUPPORTED_PROVIDERS,
  type Orchestrator,
  type SupportedProvider,
} from "./orchestrator.js";
import type { BeadsPort, HcPort, Issue, TermInfo } from "./ports.js";
import {
  discoverProjects,
  filterProjects,
  resolveProjectRef,
  type ProjectEntry,
} from "./projects.js";
import {
  formatResetIn,
  readQuotaSnapshot,
  refreshQuotaSnapshot,
  type QuotaSnapshot,
} from "./quota.js";

// ANSI helpers (zero runtime dependencies, works cleanly in hc + Ovis xterm.js)
const ESC = "\x1b[";
const ALT_ON = "\x1b[?1049h";
const ALT_OFF = "\x1b[?1049l";
const CLEAR = `${ESC}2J${ESC}H`;
const HIDE_CURSOR = `${ESC}?25l`;
const SHOW_CURSOR = `${ESC}?25h`;
const RESET = `${ESC}0m`;
const BOLD = `${ESC}1m`;
const DIM = `${ESC}2m`;
const INV = `${ESC}7m`;

const FG = {
  cyan: `${ESC}36m`,
  brightCyan: `${ESC}96m`,
  green: `${ESC}32m`,
  brightGreen: `${ESC}92m`,
  yellow: `${ESC}33m`,
  red: `${ESC}31m`,
  magenta: `${ESC}35m`,
  gray: `${ESC}90m`,
  white: `${ESC}97m`,
};

const BG = {
  header: `${ESC}48;5;236m`,
  selected: `${ESC}48;5;238m`,
  input: `${ESC}48;5;235m`,
};

// Strip ANSI codes when measuring visible width
const ANSI_RE = /\x1b\[[0-9;]*[a-zA-Z]/g;
function visLen(s: string): number {
  return s.replace(ANSI_RE, "").length;
}

function trunc(s: string, max: number): string {
  if (max <= 0) return "";
  if (s.length <= max) return s;
  if (max <= 1) return s.slice(0, max);
  return `${s.slice(0, max - 1)}…`;
}

function padRight(s: string, width: number): string {
  const len = visLen(s);
  if (len >= width) return s;
  return s + " ".repeat(width - len);
}

interface TaskRow {
  issue: Issue;
  cwd: string;
  term: TermInfo | null;
  notes: string;
}

function isCancelled(notes: string, labels?: string[]): boolean {
  return (labels?.includes("cancelled") ?? false) || notes.includes("[orch] cancelled:");
}

function statusBadge(
  status: string,
  term: TermInfo | null,
  notes = "",
  labels?: string[],
): string {
  if (status === "in_progress") {
    if (term?.status === "blocked") return `${FG.red}▲ blocked${RESET}`;
    if (term?.status === "error") return `${FG.red}✖ error${RESET}`;
    return `${FG.brightCyan}● running${RESET}`;
  }
  if (status === "open") return `${FG.yellow}○ queued${RESET}`;
  if (status === "blocked") return `${FG.red}▲ blocked${RESET}`;
  if (status === "closed") {
    return isCancelled(notes, labels)
      ? `${FG.gray}⊘ anulowane${RESET}`
      : `${FG.green}✓ done${RESET}`;
  }
  return `${FG.gray}${status}${RESET}`;
}

function formatTerm(t: TermInfo | null): string {
  if (!t) return `${FG.gray}—${RESET}`;
  const st = t.status ? `/${t.status}` : "";
  const color =
    t.state === "finished"
      ? t.exitCode === 0
        ? FG.green
        : FG.red
      : t.status === "blocked" || t.status === "error"
        ? FG.red
        : FG.cyan;
  return `${color}${t.address}${RESET} ${FG.gray}${t.state}${st}${RESET}`;
}

export async function runTui(deps: {
  orch: Orchestrator;
  beads: BeadsPort;
  hc: HcPort;
  initialCwd?: string;
}): Promise<void> {
  let cwd = resolve(deps.initialCwd ?? process.cwd());
  let projects: ProjectEntry[] = discoverProjects([cwd]);
  let rows: TaskRow[] = [];
  let selectedIdx = 0;
  let mode: "input" | "list" | "project" | "limits" = "input";
  let inputBuf = "";
  let projQuery = "";
  let projIdx = 0;
  let atIdx = 0;
  let atDismissed = false;
  let pendingCancelId: string | null = null;
  let showHistory = false;
  let preferredProvider: SupportedProvider | undefined = loadPreferredProvider();
  let quotaSnap: QuotaSnapshot | null = readQuotaSnapshot();
  let quotaRefreshing = false;
  let toast = "@projekt • #provider (np. #claude) • /prefer • /limits (l) • Ctrl+G: projekt • Tab: lista (m: provider, x: anuluj)";
  let toastIsError = false;
  let lastSync = "—";
  let selectedTail = "";
  let refreshing = false;
  let disposed = false;

  const stdout = process.stdout;
  const stdin = process.stdin;

  /** Active `@query` token at the start of inputBuf (before first space), if autocomplete is open. */
  function getAtMatches(): { query: string; matches: ProjectEntry[] } | null {
    if (mode !== "input" || atDismissed) return null;
    const m = inputBuf.match(/^@([a-zA-Z0-9._-]*)$/);
    if (!m) return null;
    const query = m[1] ?? "";
    const matches = filterProjects(projects, query);
    return { query, matches };
  }

  function render(): void {
    if (disposed) return;
    const cols = Math.max(48, stdout.columns || 100);
    const totalRows = Math.max(16, stdout.rows || 30);
    const lines: string[] = [];

    // Counts
    const cRun = rows.filter((r) => r.issue.status === "in_progress").length;
    const cQueue = rows.filter((r) => r.issue.status === "open").length;
    const cBlock = rows.filter(
      (r) => r.issue.status === "blocked" || r.term?.status === "blocked",
    ).length;
    const cDone = rows.filter((r) => r.issue.status === "closed").length;

    // 1. Header bar
    const titleLeft = `${BOLD}${FG.brightCyan} ◈ HERDR ORCHESTRATOR${RESET}`;
    const badges =
      `${FG.brightCyan}● ${cRun}${RESET}  ` +
      `${FG.yellow}○ ${cQueue}${RESET}  ` +
      `${FG.red}▲ ${cBlock}${RESET}  ` +
      `${FG.green}✓ ${cDone}${RESET}  ` +
      `${FG.gray}sync ${lastSync}${RESET} `;
    const gap = Math.max(1, cols - visLen(titleLeft) - visLen(badges));
    lines.push(`${BG.header}${titleLeft}${" ".repeat(gap)}${badges}${RESET}`);

    // 2. Subheader (active project + mode indicator)
    const modeTag =
      mode === "input"
        ? `${FG.brightGreen}[INPUT]${RESET}`
        : mode === "project"
          ? `${FG.magenta}[PROJEKT]${RESET}`
          : mode === "limits"
            ? `${FG.yellow}[LIMITY]${RESET}`
            : `${FG.brightCyan}[LISTA]${RESET}`;
    const activeProj = basename(cwd) || cwd;
    const prefTag = preferredProvider
      ? `${BOLD}${FG.brightCyan}${preferredProvider}${RESET}`
      : `${FG.gray}auto${RESET}`;
    const sub =
      ` ${modeTag}  ${FG.gray}projekt:${RESET} ${BOLD}${FG.magenta}${activeProj}${RESET} ` +
      `${FG.gray}• provider:${RESET} ${prefTag} ` +
      `${FG.gray}(${trunc(cwd, Math.max(10, cols - 50 - activeProj.length))})${RESET}`;
    lines.push(padRight(sub, cols));
    lines.push(`${FG.gray}${"─".repeat(cols)}${RESET}`);

    // Limits / Quotas full-panel view
    if (mode === "limits") {
      const snap = quotaSnap;
      const snapTime = snap?.generatedAt ? snap.generatedAt.replace("T", " ").slice(0, 19) + " UTC" : "brak";
      const statusTxt = quotaRefreshing
        ? `${FG.yellow}Odświeżam przez quota-axi...${RESET}`
        : `${FG.gray}snapshot: ${snapTime}  •  r: odśwież na żywo  •  Esc / l: wróć${RESET}`;
      lines.push(` ${BOLD}${FG.yellow}Limity providerów${RESET}  ${statusTxt}`);
      lines.push("");

      const bodyH = Math.max(4, totalRows - 7);
      const bodyLines: string[] = [];
      if (!snap || snap.providers.length === 0) {
        bodyLines.push(` ${FG.gray}Brak danych z quota-axi (~/.cache/quota-axi/quotas.json). Naciśnij 'r' aby odświeżyć.${RESET}`);
      } else {
        const nowMs = Date.now();
        for (const p of snap.providers) {
          const plan = p.plan ? `${FG.gray} (${p.plan})${RESET}` : "";
          const badge =
            p.status === "fresh"
              ? `${FG.brightGreen}● fresh${RESET}`
              : p.status === "ready"
                ? `${FG.cyan}● ready${RESET}${p.error ? ` ${FG.gray}(${p.error})${RESET}` : ""}`
                : p.status === "auth_required"
                  ? `${FG.yellow}○ ${p.error ?? "auth_required"}${RESET}`
                  : `${FG.yellow}▲ ${p.status}${p.error ? `: ${p.error}` : ""}${RESET}`;
          bodyLines.push(` ${BOLD}${FG.white}${p.label}${RESET}${plan}  ${badge}`);

          if (p.windows.length === 0 && p.status !== "ready") {
            bodyLines.push(`   ${FG.gray}— brak aktywnych okien limitów${RESET}`);
          } else {
            for (const w of p.windows) {
              const rem =
                w.percentRemaining ?? (w.percentUsed !== null ? Math.max(0, 100 - w.percentUsed) : 100);
              const clamped = Math.max(0, Math.min(100, rem));
              const barW = 16;
              const filled = Math.round((clamped / 100) * barW);
              const barColor = clamped <= 10 ? FG.red : clamped <= 30 ? FG.yellow : FG.brightGreen;
              const bar = `${barColor}${"█".repeat(filled)}${FG.gray}${"░".repeat(barW - filled)}${RESET}`;
              const resetStr = formatResetIn(w.resetsAt, nowMs);
              const resetPart = resetStr ? `  ${FG.gray}(reset ${resetStr})${RESET}` : "";
              bodyLines.push(
                `   ${padRight(`${FG.white}${trunc(w.label, 16)}${RESET}`, 16)} ${bar} ${barColor}${String(clamped).padStart(3)}% wolne${RESET}${resetPart}`,
              );
            }
          }
          bodyLines.push("");
        }
      }

      for (let i = 0; i < bodyH; i++) {
        lines.push(bodyLines[i] ?? "");
      }
      lines.push(`${FG.gray}${"─".repeat(cols)}${RESET}`);
      const footer = ` ${FG.gray}Paski pokazują ile limitu ZOSTAŁO (% wolne). Preflight pomija providerów z ≤2% wolnego.${RESET}`;
      lines.push(padRight(footer, cols));
      stdout.write(`${HIDE_CURSOR}${CLEAR}${lines.slice(0, totalRows).join("\n")}`);
      return;
    }

    // Project picker full-panel view
    if (mode === "project") {
      const filtered = filterProjects(projects, projQuery);
      projIdx = Math.max(0, Math.min(projIdx, Math.max(0, filtered.length - 1)));
      const listH = Math.max(4, totalRows - 7);
      lines.push(
        ` ${BOLD}${FG.magenta}Wybierz projekt${RESET} ${FG.gray}(${filtered.length}/${projects.length}) — wpisz filtr, ↑/↓ wybór, Enter zatwierdź, Esc anuluj${RESET}`,
      );
      const start = Math.max(
        0,
        Math.min(projIdx - Math.floor(listH / 2), Math.max(0, filtered.length - listH)),
      );
      const visible = filtered.slice(start, start + listH);
      if (visible.length === 0) {
        lines.push(` ${FG.gray}Brak pasujących projektów dla "${projQuery}".${RESET}`);
        for (let i = 1; i < listH; i++) lines.push("");
      } else {
        const nameW = Math.min(28, Math.max(16, Math.floor(cols * 0.25)));
        const srcW = 7;
        const pathW = Math.max(12, cols - nameW - srcW - 6);
        for (let i = 0; i < listH; i++) {
          const p = visible[i];
          if (!p) {
            lines.push("");
            continue;
          }
          const isSel = start + i === projIdx;
          const isCurr = p.path === cwd;
          const badge =
            p.source === "nas"
              ? `${FG.cyan}[nas]${RESET}`
              : p.source === "local"
                ? `${FG.green}[loc]${RESET}`
                : `${FG.yellow}[hc] ${RESET}`;
          const mark = isCurr ? `${FG.brightGreen}●${RESET}` : " ";
          const rowStr =
            `${isSel ? BG.selected : ""}` +
            `${isSel ? FG.brightCyan + "▸" : " "}${RESET}${isSel ? BG.selected : ""}` +
            `${mark} ` +
            padRight(`${FG.white}${trunc(p.name, nameW)}${RESET}${isSel ? BG.selected : ""}`, nameW) +
            " " +
            padRight(`${badge}${isSel ? BG.selected : ""}`, srcW) +
            " " +
            `${FG.gray}${trunc(p.path, pathW)}${RESET}`;
          lines.push(`${isSel ? BG.selected : ""}${padRight(rowStr, cols)}${RESET}`);
        }
      }
      lines.push(`${FG.gray}${"─".repeat(cols)}${RESET}`);
      const filterPrompt = `${BOLD}${FG.magenta}filtr❯ ${RESET}`;
      lines.push(
        `${BG.input} ${filterPrompt}${BG.input}${FG.white}${projQuery}${INV} ${RESET}${BG.input}${" ".repeat(Math.max(0, cols - 10 - projQuery.length))}${RESET}`,
      );
      stdout.write(`${HIDE_CURSOR}${CLEAR}${lines.slice(0, totalRows).join("\n")}`);
      return;
    }

    // Compute layout heights:
    // header(3) + tableHeader(1) + divider(1) + details(detailsH) + divider(1) + toast(1) + input(2) = totalRows
    const detailsH = Math.min(7, Math.max(4, Math.floor(totalRows * 0.28)));
    const tableH = Math.max(3, totalRows - 9 - detailsH);

    // 3. Table header
    const idW = 11;
    const stW = 13;
    const termW = 18;
    const projW = Math.min(18, Math.max(10, Math.floor(cols * 0.16)));
    const taskW = Math.max(12, cols - idW - stW - termW - projW - 6);
    const hdr =
      ` ${BOLD}${FG.gray}` +
      padRight("ID", idW) +
      " " +
      padRight("STATUS", stW) +
      " " +
      padRight("TERMINAL", termW) +
      " " +
      padRight("PROJECT", projW) +
      " " +
      padRight("TASK", taskW) +
      RESET;
    lines.push(hdr);

    // 4. Table rows
    if (rows.length === 0) {
      lines.push(` ${FG.gray}Brak zadań. Wpisz zlecenie na dole i naciśnij Enter.${RESET}`);
      for (let i = 1; i < tableH; i++) lines.push("");
    } else {
      selectedIdx = Math.max(0, Math.min(selectedIdx, rows.length - 1));
      const start = Math.max(
        0,
        Math.min(selectedIdx - Math.floor(tableH / 2), Math.max(0, rows.length - tableH)),
      );
      const visible = rows.slice(start, start + tableH);
      for (let i = 0; i < tableH; i++) {
        const r = visible[i];
        if (!r) {
          lines.push("");
          continue;
        }
        const isSel = start + i === selectedIdx;
        const proj = basename(r.cwd) || r.cwd;
        const rowStr =
          `${isSel ? BG.selected : ""}` +
          `${isSel ? FG.brightCyan + "▸" : " "}${RESET}${isSel ? BG.selected : ""}` +
          padRight(`${FG.white}${trunc(r.issue.id, idW)}${RESET}${isSel ? BG.selected : ""}`, idW) +
          " " +
          padRight(`${statusBadge(r.issue.status, r.term, r.notes, r.issue.labels)}${isSel ? BG.selected : ""}`, stW) +
          " " +
          padRight(`${formatTerm(r.term)}${isSel ? BG.selected : ""}`, termW) +
          " " +
          padRight(`${FG.magenta}${trunc(proj, projW)}${RESET}${isSel ? BG.selected : ""}`, projW) +
          " " +
          `${FG.white}${trunc(r.issue.title, taskW)}${RESET}`;
        lines.push(`${isSel ? BG.selected : ""}${padRight(rowStr, cols)}${RESET}`);
      }
    }

    // 5. Details panel for selected task
    const sel = rows[selectedIdx];
    const detTitle = sel
      ? `─ ${FG.brightCyan}${sel.issue.id}${RESET}${FG.gray} (${sel.cwd}) `
      : `─ Szczegóły `;
    const remDash = Math.max(0, cols - visLen(detTitle));
    lines.push(`${FG.gray}${detTitle}${"─".repeat(remDash)}${RESET}`);

    const detailLines: string[] = [];
    if (sel) {
      const noteLines = sel.notes
        .split("\n")
        .map((l) => l.trim())
        .filter(Boolean)
        .slice(-detailsH);
      if (selectedTail) {
        detailLines.push(`${FG.cyan}[tail ${sel.term?.address ?? ""}]${RESET}`);
        for (const l of selectedTail.split("\n").slice(-(detailsH - 1))) {
          detailLines.push(`${FG.gray}${trunc(l, cols - 2)}${RESET}`);
        }
      } else if (noteLines.length > 0) {
        for (const l of noteLines) {
          detailLines.push(`${FG.gray}${trunc(l, cols - 2)}${RESET}`);
        }
      } else {
        detailLines.push(`${FG.gray}Oczekuje na przydział przez herdr-work.service (co 15 s)...${RESET}`);
      }
    } else {
      detailLines.push(`${FG.gray}Wskazówka: dopisz " !review" na końcu zadania, aby zakolejkować automatyczne review.${RESET}`);
      detailLines.push(`${FG.gray}Komendy: /cd <katalog>  •  /ls  •  /tail  •  /quit   |   Tryb listy (Tab): ↑/↓, t (tail), r (refresh)${RESET}`);
    }
    for (let i = 0; i < detailsH; i++) {
      lines.push(` ${detailLines[i] ?? ""}`);
    }

    // 6. Optional live `@` autocomplete popup OR divider + toast
    const atState = getAtMatches();
    if (atState) {
      const shown = atState.matches.slice(0, 6);
      atIdx = Math.max(0, Math.min(atIdx, Math.max(0, shown.length - 1)));
      // Reclaim rows from the details panel so total screen height stays exact
      const popupRows = Math.max(1, shown.length) + 1;
      const trimCount = Math.min(popupRows - 1, Math.max(0, lines.length - 6));
      for (let k = 0; k < trimCount; k++) lines.pop();

      const hdrTxt = `─ @projekty (${atState.matches.length}) — ↑/↓ wybór, Tab/Enter wstaw, Esc ukryj `;
      lines.push(`${FG.magenta}${hdrTxt}${"─".repeat(Math.max(0, cols - visLen(hdrTxt)))}${RESET}`);
      if (shown.length === 0) {
        lines.push(` ${FG.gray}Brak projektu pasującego do "@${atState.query}"${RESET}`);
      } else {
        for (let i = 0; i < shown.length; i++) {
          const p = shown[i]!;
          const isSel = i === atIdx;
          const badge = p.source === "nas" ? `${FG.cyan}[nas]${RESET}` : `${FG.green}[loc]${RESET}`;
          const rowStr =
            `${isSel ? BG.selected : ""}` +
            `${isSel ? FG.brightCyan + "▸ " : "  "}${RESET}${isSel ? BG.selected : ""}` +
            padRight(`${FG.white}@${trunc(p.name, 24)}${RESET}${isSel ? BG.selected : ""}`, 26) +
            " " +
            `${badge}${isSel ? BG.selected : ""} ` +
            `${FG.gray}${trunc(p.path, Math.max(10, cols - 38))}${RESET}`;
          lines.push(`${isSel ? BG.selected : ""}${padRight(rowStr, cols)}${RESET}`);
        }
      }
    } else {
      lines.push(`${FG.gray}${"─".repeat(cols)}${RESET}`);
      const toastColor = toastIsError ? FG.red : FG.gray;
      lines.push(` ${toastColor}${trunc(toast, cols - 2)}${RESET}`);
    }

    // 7. Prompt bar
    const promptPrefix = mode === "input" ? `${BOLD}${FG.brightGreen}work❯ ${RESET}` : `${FG.gray}work❯ ${RESET}`;
    const maxInput = Math.max(10, cols - 9);
    const shownInput = inputBuf.length > maxInput ? inputBuf.slice(inputBuf.length - maxInput) : inputBuf;
    const cursorBlock = mode === "input" ? `${INV} ${RESET}` : "";
    lines.push(`${BG.input} ${promptPrefix}${BG.input}${FG.white}${shownInput}${cursorBlock}${RESET}${BG.input}${" ".repeat(Math.max(0, cols - 8 - shownInput.length - (mode === "input" ? 1 : 0)))}${RESET}`);

    stdout.write(`${HIDE_CURSOR}${CLEAR}${lines.slice(0, totalRows).join("\n")}`);
  }

  async function refresh(showMsg = false): Promise<void> {
    if (refreshing || disposed) return;
    refreshing = true;
    try {
      const terms = await deps.hc.list();
      const loaded: TaskRow[] = [];
      const statuses = showHistory
        ? ["in_progress", "open", "blocked", "closed"]
        : ["in_progress", "open", "blocked"];
      for (const status of statuses) {
        const list = await deps.beads.list({ labels: [ORCH_LABEL], status });
        const slice = status === "closed" ? list.slice(-8).reverse() : list;
        for (const issue of slice) {
          const full = await deps.beads.show(issue.id).catch(() => issue);
          const meta = decodeDescription(full.description).meta;
          const term = terms.filter((t) => t.name?.startsWith(`w-${issue.id}`)).at(-1) ?? null;
          loaded.push({
            issue: full,
            cwd: meta?.cwd ?? "?",
            term,
            notes: full.notes ?? "",
          });
        }
      }
      rows = loaded;
      const now = new Date();
      lastSync = now.toTimeString().slice(0, 8);
      if (showMsg) {
        toast = `Odświeżono (${rows.length} zadań)`;
        toastIsError = false;
      }
    } catch (e) {
      toast = `Błąd odświeżania: ${e instanceof Error ? e.message : String(e)}`;
      toastIsError = true;
    } finally {
      refreshing = false;
      render();
    }
  }

  async function loadSelectedTail(): Promise<void> {
    const sel = rows[selectedIdx];
    if (!sel?.term) {
      toast = "Wybrane zadanie nie ma jeszcze terminala hc.";
      toastIsError = true;
      render();
      return;
    }
    try {
      selectedTail = (await deps.hc.tail(sel.term.address, 8)).trim();
      toast = `Podgląd ${sel.term.address} (hc attach ${sel.term.address} aby przejąć)`;
      toastIsError = false;
    } catch (e) {
      toast = `Nie udało się odczytać ${sel.term.address}: ${e instanceof Error ? e.message : String(e)}`;
      toastIsError = true;
    }
    render();
  }

  async function handleSubmitLine(raw: string): Promise<void> {
    const line = raw.trim();
    if (!line) return;
    selectedTail = "";
    try {
      if (line === "/quit" || line === "/exit") {
        cleanup();
        return;
      }
      // Ignore incoming hc/herdr-handoff parent notifications so they are NEVER queued as new tasks!
      if (/^\[(herdr-handoff|herdr|hc|orch)\]/i.test(line)) {
        toast = `Powiadomienie: ${trunc(line, 90)}`;
        toastIsError = false;
        render();
        return;
      }
      if (line === "/help") {
        toast = "@projekt • #claude/#codex/#opencode/#pi • /prefer <p|auto> • /limits (l) • /history (h) • /cancel [id] • Tab: lista (m, h, x)";
        toastIsError = false;
        render();
        return;
      }
      if (line === "/history" || line === "/h") {
        showHistory = !showHistory;
        toast = showHistory
          ? "Historia włączona (pokazuje zakończone i anulowane)"
          : "Historia ukryta (tylko aktywne zadania)";
        toastIsError = false;
        await refresh(false);
        return;
      }
      if (line === "/prefer" || line.startsWith("/prefer ")) {
        const arg = line.slice("/prefer".length).trim().toLowerCase();
        if (!arg) {
          toast = `Preferowany provider: ${preferredProvider ?? "auto"}  (użyj: /prefer claude|codex|opencode|pi|auto)`;
          toastIsError = false;
          render();
          return;
        }
        if (arg === "auto" || arg === "none" || arg === "default") {
          preferredProvider = undefined;
          savePreferredProvider(undefined);
          toast = "✓ Preferowany provider: auto (decyduje use-jev + limity)";
          toastIsError = false;
          render();
          return;
        }
        const norm = normalizeProvider(arg);
        if (!norm) {
          throw new Error(`Nieznany provider "${arg}". Dostępne: ${SUPPORTED_PROVIDERS.join(", ")}, auto`);
        }
        preferredProvider = norm;
        savePreferredProvider(norm);
        toast = `✓ Preferowany provider: ${norm} (preflight nadal pominie go, jeśli limit ≤2% wolnego)`;
        toastIsError = false;
        render();
        return;
      }
      if (line === "/limits" || line === "/quotas" || line === "/l") {
        quotaSnap = readQuotaSnapshot();
        mode = "limits";
        render();
        return;
      }
      if (line === "/cancel" || line.startsWith("/cancel ")) {
        const argId = line.slice("/cancel".length).trim();
        const targetId = argId || rows[selectedIdx]?.issue.id;
        if (!targetId) throw new Error("Podaj ID zadania: /cancel <taskId> (lub zaznacz w liście)");
        toast = `Zatrzymuję i anuluję ${targetId}...`;
        toastIsError = false;
        render();
        const res = await deps.orch.cancel(targetId);
        toast = `✓ Anulowano ${targetId} (zabite terminale: ${res.killedTerminals.join(", ") || "brak"}, zamknięte subtaski: ${res.closedSubtasks.length})`;
        toastIsError = false;
        await refresh(false);
        return;
      }
      if (line === "/p" || line === "/project" || line === "/projects") {
        projects = discoverProjects([cwd]);
        projQuery = "";
        projIdx = Math.max(0, projects.findIndex((p) => p.path === cwd));
        mode = "project";
        render();
        return;
      }
      if (line === "/r" || line === "/ls" || line === "/refresh") {
        await refresh(true);
        return;
      }
      if (line === "/tail") {
        await loadSelectedTail();
        return;
      }
      if (line.startsWith("/cd ")) {
        const target = resolve(cwd, line.slice(4).trim());
        if (!existsSync(target) || !statSync(target).isDirectory()) {
          throw new Error(`Nie jest katalogiem: ${target}`);
        }
        cwd = target;
        toast = `Ustawiono katalog roboczy: ${cwd}`;
        toastIsError = false;
        render();
        return;
      }
      if (line.startsWith("/")) {
        throw new Error(`Nieznana komenda: ${line} (wpisz /help)`);
      }

      // Support inline `@projectName <task>` and `#provider` (e.g. `#claude`, `#codex`, `#opencode`, `#pi`) shorthand!
      let targetCwd = cwd;
      let taskLine = line;
      let taskProvider: SupportedProvider | undefined = preferredProvider;

      const provRe = /(?:^|\s)#(claude|codex|opencode|pi|auto)\b/i;
      const provMatch = taskLine.match(provRe);
      if (provMatch) {
        taskProvider = normalizeProvider(provMatch[1]);
        taskLine = taskLine.replace(provRe, " ").replace(/\s+/g, " ").trim();
      }

      const atMatch = taskLine.match(/^@([a-zA-Z0-9._-]+)\s+(.+)$/);
      if (atMatch) {
        projects = discoverProjects([cwd]);
        const matched = resolveProjectRef(atMatch[1]!, projects);
        if (!matched) {
          throw new Error(
            `Nie znaleziono projektu "@${atMatch[1]}" — wpisz @ aby wybrać z podpowiedzi lub Ctrl+G.`,
          );
        }
        targetCwd = matched.path;
        taskLine = atMatch[2]!.trim();
      }

      const review = / !review$/.test(taskLine);
      const text = review ? taskLine.replace(/ !review$/, "") : taskLine;
      toast = `Dodaję zadanie do Beads (${basename(targetCwd)}${taskProvider ? `, pref: ${taskProvider}` : ""})...`;
      toastIsError = false;
      render();
      const id = await deps.orch.submit(text, {
        cwd: targetCwd,
        review,
        preferredProvider: taskProvider,
      });
      toast = `✓ Zakolejkowano ${id} → ${basename(targetCwd)}${taskProvider ? ` [pref: ${taskProvider}]` : ""}${review ? " (+review)" : ""}`;
      toastIsError = false;
      await refresh(false);
    } catch (e) {
      toast = `Błąd: ${e instanceof Error ? e.message : String(e)}`;
      toastIsError = true;
      render();
    }
  }

  const timer = setInterval(() => {
    void refresh(false);
  }, 5_000);

  let resolveDone!: () => void;
  const donePromise = new Promise<void>((r) => {
    resolveDone = r;
  });

  function cleanup(): void {
    if (disposed) return;
    disposed = true;
    clearInterval(timer);
    stdout.off("resize", render);
    stdin.off("data", onData);
    if (stdin.isTTY) stdin.setRawMode(false);
    stdin.pause();
    stdout.write(`${SHOW_CURSOR}${ALT_OFF}`);
    resolveDone();
  }

  function onData(chunk: Buffer): void {
    const s = chunk.toString("utf8");

    // Ctrl+C always exits cleanly
    if (s === "\x03") {
      cleanup();
      return;
    }

    // Ctrl+G opens/closes the full project picker from any mode (safe in browsers/Ovis, unlike Ctrl+P!)
    if (s === "\x07") {
      if (mode === "project") {
        mode = "input";
      } else {
        projects = discoverProjects([cwd]);
        projQuery = "";
        projIdx = Math.max(0, projects.findIndex((p) => p.path === cwd));
        mode = "project";
      }
      render();
      return;
    }

    if (mode === "limits") {
      if (s === "\x1b" || s === "q" || s === "l" || s === "\t") {
        mode = "input";
        render();
        return;
      }
      if (s === "r" && !quotaRefreshing) {
        quotaRefreshing = true;
        render();
        void refreshQuotaSnapshot()
          .then((snap) => {
            quotaSnap = snap;
            quotaRefreshing = false;
            render();
          })
          .catch(() => {
            quotaRefreshing = false;
            render();
          });
        return;
      }
      return;
    }

    if (mode === "project") {
      const filtered = filterProjects(projects, projQuery);
      if (s === "\x1b" || s === "\t") {
        mode = "input";
        render();
        return;
      }
      if (s === "\x1b[A") {
        projIdx = Math.max(0, projIdx - 1);
        render();
        return;
      }
      if (s === "\x1b[B") {
        projIdx = Math.min(Math.max(0, filtered.length - 1), projIdx + 1);
        render();
        return;
      }
      if (s === "\r" || s === "\n") {
        const picked = filtered[projIdx];
        if (picked) {
          cwd = picked.path;
          toast = `✓ Aktywny projekt: ${picked.name} (${picked.path})`;
          toastIsError = false;
        }
        mode = "input";
        render();
        return;
      }
      if (s === "\x7f" || s === "\b") {
        projQuery = projQuery.slice(0, -1);
        projIdx = 0;
        render();
        return;
      }
      if (s === "\x15") {
        projQuery = "";
        projIdx = 0;
        render();
        return;
      }
      if (s.startsWith("\x1b")) return;
      const clean = s.replace(/[\r\n]/g, "");
      if (clean) {
        projQuery += clean;
        projIdx = 0;
        render();
      }
      return;
    }

    // Handle active `@` autocomplete navigation/selection before default Tab/Esc/Arrow handlers
    const atState = getAtMatches();
    if (atState) {
      const shown = atState.matches.slice(0, 6);
      if (s === "\x1b[A" && shown.length > 0) {
        atIdx = Math.max(0, atIdx - 1);
        render();
        return;
      }
      if (s === "\x1b[B" && shown.length > 0) {
        atIdx = Math.min(shown.length - 1, atIdx + 1);
        render();
        return;
      }
      if ((s === "\t" || s === "\r" || s === "\n") && shown.length > 0) {
        const picked = shown[Math.min(atIdx, shown.length - 1)]!;
        inputBuf = `@${picked.name} `;
        atIdx = 0;
        render();
        return;
      }
      if (s === "\x1b") {
        atDismissed = true;
        render();
        return;
      }
    }

    // Tab toggles between input and list mode
    if (s === "\t") {
      mode = mode === "input" ? "list" : "input";
      selectedTail = "";
      render();
      return;
    }

    // Escape switches to list mode
    if (s === "\x1b") {
      mode = "list";
      render();
      return;
    }

    // Arrow keys work in both modes for navigating the table
    if (s === "\x1b[A") {
      if (rows.length > 0) {
        selectedIdx = Math.max(0, selectedIdx - 1);
        selectedTail = "";
        render();
      }
      return;
    }
    if (s === "\x1b[B") {
      if (rows.length > 0) {
        selectedIdx = Math.min(rows.length - 1, selectedIdx + 1);
        selectedTail = "";
        render();
      }
      return;
    }

    if (mode === "list") {
      if (s === "q") return cleanup();
      if (s === "x") {
        const sel = rows[selectedIdx];
        if (!sel) return;
        if (pendingCancelId === sel.issue.id) {
          pendingCancelId = null;
          toast = `Zatrzymuję i anuluję ${sel.issue.id}...`;
          toastIsError = false;
          render();
          void deps.orch
            .cancel(sel.issue.id)
            .then(async (res) => {
              toast = `✓ Anulowano ${sel.issue.id} (zabite: ${res.killedTerminals.join(", ") || "brak"}, subtaski: ${res.closedSubtasks.length})`;
              toastIsError = false;
              await refresh(false);
            })
            .catch((e) => {
              toast = `Błąd anulowania: ${e instanceof Error ? e.message : String(e)}`;
              toastIsError = true;
              render();
            });
        } else {
          pendingCancelId = sel.issue.id;
          toast = `Potwierdź zatrzymanie i anulowanie ${sel.issue.id}: naciśnij ponownie 'x' (inny klawisz anuluje)`;
          toastIsError = true;
          render();
        }
        return;
      }
      pendingCancelId = null;
      if (s === "p") {
        projects = discoverProjects([cwd]);
        projQuery = "";
        projIdx = Math.max(0, projects.findIndex((p) => p.path === cwd));
        mode = "project";
        render();
        return;
      }
      if (s === "l") {
        quotaSnap = readQuotaSnapshot();
        mode = "limits";
        render();
        return;
      }
      if (s === "h") {
        showHistory = !showHistory;
        toast = showHistory
          ? "Historia włączona (pokazuje zakończone i anulowane)"
          : "Historia ukryta (tylko aktywne zadania)";
        toastIsError = false;
        void refresh(false);
        return;
      }
      if (s === "m") {
        const order: Array<SupportedProvider | undefined> = [undefined, ...SUPPORTED_PROVIDERS];
        const idx = order.indexOf(preferredProvider);
        preferredProvider = order[(idx + 1) % order.length];
        savePreferredProvider(preferredProvider);
        toast = `✓ Preferowany provider: ${preferredProvider ?? "auto"}`;
        toastIsError = false;
        render();
        return;
      }
      if (s === "i" || s === "n") {
        mode = "input";
        render();
        return;
      }
      if (s === "k" && rows.length > 0) {
        selectedIdx = Math.max(0, selectedIdx - 1);
        selectedTail = "";
        render();
        return;
      }
      if (s === "j" && rows.length > 0) {
        selectedIdx = Math.min(rows.length - 1, selectedIdx + 1);
        selectedTail = "";
        render();
        return;
      }
      if (s === "r") {
        void refresh(true);
        return;
      }
      if (s === "t" || s === "\r" || s === "\n") {
        void loadSelectedTail();
        return;
      }
      return;
    }

    // Input mode
    if (s === "\r" || s === "\n") {
      const line = inputBuf;
      inputBuf = "";
      render();
      void handleSubmitLine(line);
      return;
    }
    if (s === "\x7f" || s === "\b") {
      if (inputBuf.length > 0) {
        inputBuf = inputBuf.slice(0, -1);
        atIdx = 0;
        atDismissed = false;
        render();
      }
      return;
    }
    if (s === "\x15") {
      // Ctrl+U clears line
      inputBuf = "";
      atIdx = 0;
      atDismissed = false;
      render();
      return;
    }
    // Ignore other escape sequences
    if (s.startsWith("\x1b")) return;

    // Append printable text (including pasted multi-char chunks, stripping newlines)
    const clean = s.replace(/[\r\n]/g, " ");
    if (clean) {
      if (inputBuf === "" && clean.startsWith("@")) {
        projects = discoverProjects([cwd]);
      }
      inputBuf += clean;
      atIdx = 0;
      atDismissed = false;
      render();
    }
  }

  stdout.write(ALT_ON);
  if (stdin.isTTY) stdin.setRawMode(true);
  stdin.resume();
  stdin.on("data", onData);
  stdout.on("resize", render);
  process.once("SIGINT", cleanup);
  process.once("SIGTERM", cleanup);

  render();
  void refresh(false);
  await donePromise;
}

/** Standalone live-refreshing ANSI dashboard for the pinned `⚡ Limity` tab in Ovis. */
export async function runLimitsTui(): Promise<void> {
  const stdout = process.stdout;
  const stdin = process.stdin;
  let snap: QuotaSnapshot | null = readQuotaSnapshot();
  let refreshing = false;
  let disposed = false;

  function render(): void {
    if (disposed) return;
    const cols = Math.max(48, stdout.columns || 100);
    const totalRows = Math.max(16, stdout.rows || 30);
    const lines: string[] = [];

    const titleLeft = `${BOLD}${FG.yellow} ⚡ PROVIDER LIMITS${RESET}`;
    const snapTime = snap?.generatedAt ? snap.generatedAt.replace("T", " ").slice(0, 19) + " UTC" : "brak";
    const right = refreshing
      ? `${FG.yellow}odświeżam quota-axi...${RESET} `
      : `${FG.gray}snapshot ${snapTime}${RESET} `;
    const gap = Math.max(1, cols - visLen(titleLeft) - visLen(right));
    lines.push(`${BG.header}${titleLeft}${" ".repeat(gap)}${right}${RESET}`);
    lines.push(
      padRight(
        ` ${FG.gray}r: odśwież na żywo  •  auto-sync co 60s  •  paski pokazują % wolne (preflight pomija ≤2%)${RESET}`,
        cols,
      ),
    );
    lines.push(`${FG.gray}${"─".repeat(cols)}${RESET}`);

    const bodyLines: string[] = [""];
    if (!snap || snap.providers.length === 0) {
      bodyLines.push(` ${FG.gray}Brak danych z quota-axi (~/.cache/quota-axi/quotas.json). Naciśnij 'r' aby pobrać.${RESET}`);
    } else {
      const nowMs = Date.now();
      for (const p of snap.providers) {
        const plan = p.plan ? `${FG.gray} (${p.plan})${RESET}` : "";
        const badge =
          p.status === "fresh"
            ? `${FG.brightGreen}● fresh${RESET}`
            : p.status === "ready"
              ? `${FG.cyan}● ready${RESET}${p.error ? ` ${FG.gray}(${p.error})${RESET}` : ""}`
              : p.status === "auth_required"
                ? `${FG.yellow}○ ${p.error ?? "auth_required"}${RESET}`
                : `${FG.yellow}▲ ${p.status}${p.error ? `: ${p.error}` : ""}${RESET}`;
        bodyLines.push(` ${BOLD}${FG.white}${p.label}${RESET}${plan}  ${badge}`);

        if (p.windows.length === 0 && p.status !== "ready") {
          bodyLines.push(`   ${FG.gray}— brak aktywnych okien limitów${RESET}`);
        } else {
          for (const w of p.windows) {
            const rem =
              w.percentRemaining ?? (w.percentUsed !== null ? Math.max(0, 100 - w.percentUsed) : 100);
            const clamped = Math.max(0, Math.min(100, rem));
            const barW = Math.min(24, Math.max(12, Math.floor(cols * 0.22)));
            const filled = Math.round((clamped / 100) * barW);
            const barColor = clamped <= 10 ? FG.red : clamped <= 30 ? FG.yellow : FG.brightGreen;
            const bar = `${barColor}${"█".repeat(filled)}${FG.gray}${"░".repeat(barW - filled)}${RESET}`;
            const resetStr = formatResetIn(w.resetsAt, nowMs);
            const resetPart = resetStr ? `  ${FG.gray}(reset ${resetStr})${RESET}` : "";
            bodyLines.push(
              `   ${padRight(`${FG.white}${trunc(w.label, 16)}${RESET}`, 16)} ${bar} ${barColor}${String(clamped).padStart(3)}% wolne${RESET}${resetPart}`,
            );
          }
        }
        bodyLines.push("");
      }
    }

    const bodyH = Math.max(4, totalRows - 4);
    for (let i = 0; i < bodyH; i++) lines.push(bodyLines[i] ?? "");
    lines.push(`${FG.gray}${"─".repeat(cols)}${RESET}`);

    stdout.write(`${HIDE_CURSOR}${CLEAR}${lines.slice(0, totalRows).join("\n")}`);
  }

  async function doLiveRefresh(): Promise<void> {
    if (refreshing || disposed) return;
    refreshing = true;
    render();
    try {
      snap = await refreshQuotaSnapshot();
    } finally {
      refreshing = false;
      render();
    }
  }

  let resolveDone!: () => void;
  const donePromise = new Promise<void>((r) => (resolveDone = r));

  const cacheTimer = setInterval(() => {
    snap = readQuotaSnapshot();
    render();
  }, 15_000);

  const liveTimer = setInterval(() => {
    void doLiveRefresh();
  }, 300_000);

  function cleanup(): void {
    if (disposed) return;
    disposed = true;
    clearInterval(cacheTimer);
    clearInterval(liveTimer);
    stdout.off("resize", render);
    stdin.off("data", onData);
    if (stdin.isTTY) stdin.setRawMode(false);
    stdin.pause();
    stdout.write(`${SHOW_CURSOR}${ALT_OFF}`);
    resolveDone();
  }

  function onData(chunk: Buffer): void {
    const s = chunk.toString("utf8");
    if (s === "\x03" || s === "q") return cleanup();
    if (s === "r" || s === "R") void doLiveRefresh();
  }

  stdout.write(ALT_ON);
  if (stdin.isTTY) stdin.setRawMode(true);
  stdin.resume();
  stdin.on("data", onData);
  stdout.on("resize", render);
  process.once("SIGINT", cleanup);
  process.once("SIGTERM", cleanup);

  render();
  await donePromise;
}
