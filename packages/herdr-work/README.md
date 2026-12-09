# herdr-work

Jeden punkt wejścia do zlecenia i deterministycznej orkiestracji pracy agentów nad **Herdr (`hc`)**, **Beads** i **use-jev** (przez Splicedock).

## Jak to działa

1. **Punkt wejścia — terminal `orch` (w `hc` i w Ovis WebUI) lub komenda `work`:**
   - Otwórz terminal `orch` w **Ovis** (WebUI) albo w powłoce (`hc attach orch`) i po prostu wpisz, co ma zostać zrobione (np. `/cd /sciezka/do/repo`, potem opis zadania; dopisek ` !review` kolejkuje automatyczne review read-only po zakończeniu).
   - Albo z dowolnego terminala: `work "Dodaj testy do src/lru.ts" --cwd /sciezka/do/repo [--review]`.
2. **Deterministyczny daemon (`herdr-work.service`, bez LLM w pętli):**
   - Co 15 s pilnuje kolejki w **Beads** (`label: orch`, atomowy `beads__claim`),
   - Dla każdego nowego zadania pyta **`use_jev__route_task`** o dobór modelu/szablonu/hosta (`target`, `fallback`, `escalate`),
   - Uruchamia właściwego agenta w osobnym terminalu **`hc`** z `--parent orch` (dzięki czemu notatki o zakończeniu wracają do terminala `orch`),
   - Monitoruje status (`done`, `blocked`, `error`, `exit_code`), przy błędzie robi automatyczny **failover** (`target → fallback → escalate`), a po sukcesie zapisuje podsumowanie w notatce Beads i zamyka zadanie (opcjonalnie kolejkując zadanie `Review: ...`).

## Komendy

```bash
hc attach orch                        # podłącz się do dedykowanego terminala orkiestratora (albo otwórz 'orch' w Ovis)
work "Co ma być zrobione" [--cwd DIR] [--review] [--priority N]
work ls                               # aktywne zadania (in_progress, open, blocked) i ich terminale hc
work open                             # uruchom terminal 'orch', jeśli nie działa
work once                             # jeden przebieg pętli orkiestratora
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

Usługa systemd wczytuje ten plik przez `EnvironmentFile=-%h/.config/kstack/env` (brak pliku nie jest błędem).

## Usługa i testy

```bash
systemctl --user status herdr-work.service
journalctl --user -u herdr-work.service -f
cd ~/Code/kstack/packages/herdr-work && npm test
```
