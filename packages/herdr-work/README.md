# herdr-work

Bezstanowe CLI do orkiestracji pracy agentów nad **Herdr (`hc`)** i **use-jev** (przez Splicedock).

## Jak to działa

`work` jest bezstanowym CLI (bez daemona, TUI i kolejki). Wypisuje JSON, a decyzje podejmuje
agent **orchestrator** (szablon `herdr/templates/orchestrator.md`, działa w przestrzeni
◈ Orchestrator), prowadzony przez skill Splicedock `herdr-orchestrator`
(źródło: `splicedock/skills/herdr-orchestrator/SKILL.md`).

1. `work snapshot` — tylko do odczytu: przestrzenie herdr (id, nazwa, folder, taby) z terminalami
   (`address`, `name`, `agent`, `status`, `turn`, `cwd`, `parent`) oraz `unplaced`.
2. `work dispatch` — wysyła zadanie do istniejącego agenta albo uruchamia nowego:
   - `auto` z `--to`: `idle`/`done` → dopisanie (`hc send --if idle`), `working` → kolejka
     (`--if working`), `blocked`/`error` → błąd JSON (nigdy `--force`). Bez `--to` → nowy agent.
   - `new`: routing przez use-jev, cwd = folder przestrzeni lub `--cwd`, umieszczenie w przestrzeni.
     Nigdy w przestrzeni orchestratora.
   - Przestrzeń: dokładne dopasowanie folderu, potem najdłuższy prefiks (też `<folder>-wt/...`).
     Brak dopasowania to błąd z listą kandydatów, bez cichego fallbacku.
   - Błąd = kod wyjścia ≠ 0 i JSON `{error, code, ...}` na stdout.
3. `work handoff` — oficjalne wejście do orkiestratora dla innych agentów i ludzi: przekazuje
   zadanie agentowi orchestrator w przestrzeni ◈ Orchestrator (on wybiera przestrzeń i agenta
   przez `work dispatch`). Żywy orchestrator `idle`/`done` → dopisanie, `working` → kolejka,
   `blocked`/`error` → błąd `orchestrator_not_ready` (nigdy `--force`, nigdy drugi orchestrator
   obok). Brak żywego → nowy z szablonu `orchestrator`, przypięty do ◈ Orchestrator (jedyny
   przypadek, gdy coś trafia do tej przestrzeni). Wiadomość ma nagłówek
   `[work handoff] kind=start|delegate [from=<t>] [reply=yes]`; z `--reply` orchestrator
   odsyła `[work placed] …` do terminala nadawcy. Skille: `splicedock/skills/herdr-start-work`
   (nowa praca) i `splicedock/skills/herdr-delegate` (delegowanie z odpowiedzią).

## Komendy

```bash
work snapshot
work dispatch --task "Co ma być zrobione" (--space ID|NAZWA | --cwd DIR) \
  [--to TERMINAL] [--mode auto|append|queue|new] [--name NAZWA]
work handoff --task "Brief" [--kind start|delegate] [--from TERMINAL] [--reply] [--name NAZWA]
work limits [--refresh]               # limity subskrypcji (tekst)
work delegate ...                     # delegowanie zadania (bez zmian)
```

## Konfiguracja

Wartości hosta i endpointów nie są zaszyte w kodzie. Każdy klucz czytany jest najpierw ze
zmiennej środowiskowej, potem z pliku `${XDG_CONFIG_HOME:-~/.config}/kstack/env`
(linie `KLUCZ=WARTOŚĆ`, `#` na początku linii to komentarz, wartość może być w `'...'` lub `"..."`).
Brak wymaganego klucza kończy się błędem z nazwą klucza i ścieżką pliku.

| Klucz | Wymagany | Opis |
|-------|----------|------|
| `KSTACK_SPLICEDOCK_URL` | tak (chyba że ustawiono `WORK_SPLICEDOCK_URL`) | Bazowy URL Splicedock MCP bez query, np. `https://splicedock.example.invalid/mcp`. Pakiet dokleja `?profile=workspace`. |
| `KSTACK_MAIN_HOST` | tak (chyba że ustawiono `WORK_HOST`) | Nazwa maszyny w Herdr dla hosta homelab, np. `main-host`. |
| `KSTACK_NAS_CODE_ROOT` | nie | Ścieżka katalogu kodu na NAS, np. `/mnt/nas/code`. Bez niej ten katalog jest pomijany. Projekty spod tej ścieżki mają źródło `nas`. |
| `WORK_HOST` | nie | Nadpisuje `KSTACK_MAIN_HOST` (tylko zmienna środowiskowa). |
| `WORK_SPLICEDOCK_URL` | nie | Pełny URL Splicedock, nadpisuje `KSTACK_SPLICEDOCK_URL` (bez dokładania query). |

Przykład `~/.config/kstack/env`:

```bash
KSTACK_SPLICEDOCK_URL=https://splicedock.example.invalid/mcp
KSTACK_MAIN_HOST=main-host
KSTACK_NAS_CODE_ROOT=/mnt/nas/code
```

## Testy

```bash
cd ~/Code/kstack/packages/herdr-work && npm test
```
