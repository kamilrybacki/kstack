# herdr-work

Jeden punkt wejścia do zlecenia i deterministycznej orkiestracji pracy agentów nad **Herdr (`hc`)**, **Beads** i **use-jev** (przez Splicedock).

## Jak to działa

1. **Punkt wejścia — terminal `orch` (w `hc` i w Ovis WebUI) lub komenda `work`:**
   - Otwórz terminal `orch` w **Ovis** (`https://ovis.example.invalid`) albo w powłoce (`hc attach orch`) i po prostu wpisz, co ma zostać zrobione (np. `/cd /sciezka/do/repo`, potem opis zadania; dopisek ` !review` kolejkuje automatyczne review read-only po zakończeniu).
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

## Usługa i testy

```bash
systemctl --user status herdr-work.service
journalctl --user -u herdr-work.service -f
cd ~/Code/kstack/packages/herdr-work && npm test
```
