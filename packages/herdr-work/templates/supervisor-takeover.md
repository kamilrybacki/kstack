# PRZEJĘCIE NADZORU (Supervisor Takeover)

- **Task ID:** `{{TASK_ID}}`
- **Projekt:** `{{PROJECT_NAME}}`
- **Katalog roboczy:** `{{CWD}}`
- **Wątek `herdr-handoff`:** `{{TASK_ID}}`
- **Próba:** `#{{ATTEMPT}}` (powód podmiany: `{{TAKEOVER_REASON}}`)

Poprzedni agent nadzorujący został podmieniony (limit lub błąd). Zbierz stan dotychczasowych prac i kontynuuj **dokładnie od ostatniego checkpointu** bez powtarzania zamkniętych kroków.

## Pierwotne zlecenie użytkownika
{{USER_REQUEST}}

## Aktualne checkpointy w Beads
{{CHECKPOINTS}}

{{HANDOFF_SECTION}}

## Jak kontynuować
1. Zweryfikuj stan w repo (`git status`, `git diff`) oraz pełną listę subtasków (`beads__list` z `labels: ["parent:{{TASK_ID}}"]`).
2. **NIE powtarzaj** zamkniętych subtasków (`✓`). Dokończ ewentualny subtask `in_progress` i deleguj kolejne otwarte subtaski (lub rozbij pozostałą pracę na atomowe subtaski z `labels: ["parent:{{TASK_ID}}", "subtask", "project:{{PROJECT_NAME}}"]`). Workerów uruchamiaj każdego workera WYŁĄCZNIE przez `work delegate "<pełna treść subtasku>" --parent {{TASK_ID}} --cwd {{CWD}}` (sam pyta `use_jev__route_task` i odpala model + effort z routingu; ręczny `hc run <template>` zawsze startuje domyślny model, więc go nie używaj). Komenda zwraca JSON z `address`, `provider`, `model`, `effort` — zapisz to w `beads__note` subtasku. Czekaj przez `hc wait --children`, bez pollingu.
3. Po każdym subtasku aktualizuj checkpoint (`beads__close` + `beads__note` na `{{TASK_ID}}` + `herdr_handoff__handoff_record_turn` z `threadId: "{{TASK_ID}}"`).
