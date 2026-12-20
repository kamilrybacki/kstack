# herdr-handoff

MVP warstwy przekazywania rozmowy **Claude Code ↔ Codex** nad **Herdr (`hc`)**, inspirowanej architekturą **T3 Code** (`Orchestrator.ts`, `ContextHandoffService.ts`, `ContextHandoffDelivery.ts`, commit `0309b3fcba2b1169e4a9ae8a7d6996620b222188`).

## Podział odpowiedzialności (punkt integracji)

- **`hc` (`herdr-core`)** zarządza terminalami PTY, ich uruchamianiem, podłączaniem (`hc attach`) i etykietami (`hc label`).
- **`herdr-handoff`** jest warstwą nad `hc`, która łączy natywne sesje Claude Code i Codex w **jeden logiczny wątek** (`threadId`) w tym samym katalogu roboczym / git worktree, śledzi kursory dostarczenia per sesja i generuje deterministyczny handoff kontekstu ze strukturalnych zdarzeń (bez scrapowania scrollbacku PTY).

## Mapowanie na wzorzec T3 Code

| Mechanizm T3 Code | Implementacja w `herdr-handoff` |
| --- | --- |
| `Orchestrator.ts` (wybór delty) | [`src/handoff-service.ts`](src/handoff-service.ts) → `selectCoveredRuns()`: przy pierwszym przełączeniu pełna historia (`full_thread_summary`), przy powrocie do wcześniejszej sesji wyłącznie brakujące tury (`delta_since_target_last_seen`, `ordinal > cursor`). |
| `ContextHandoffService.ts` (selekcja bez modelu) | [`src/handoff-service.ts`](src/handoff-service.ts) → `selectHistory()` + `renderHandoffContext()`: deterministyczny budżet znaków zachowujący pierwszą prośbę użytkownika + najnowsze wiadomości i wyniki narzędzi w ścisłej chronologii, wyraźnie oddzielony od `<current_user_request>`. |
| `ContextHandoffDelivery.ts` (zapis przed/po + retry) | [`src/orchestrator.ts`](src/orchestrator.ts) → `HandoffOrchestrator`: zapis `pending` przed wywołaniem CLI, zatwierdzenie `delivered` i przesunięcie `deliveredUpToOrdinal` dopiero po potwierdzonym przyjęciu tury, oraz `probeDelivery()` / `ContextHandoffDeliveryUncertainError` chroniące przed podwójnym wstrzyknięciem po niejednoznacznym błędzie. |

## Wymagania

- Node.js >= 20
- `claude` (Claude Code CLI) i/lub `codex` (OpenAI Codex CLI) w `PATH`
- opcjonalnie `hc` (`~/.local/bin/hc`) do otwierania/etykietowania interaktywnych terminali Herdr

## Instalacja i budowanie

```bash
cd ~/Code/kstack/packages/herdr-handoff
npm install
npm run build
npm test
```

Opcjonalnie dodaj lokalny symlink do `~/.local/bin`:

```bash
ln -sf ~/Code/kstack/packages/herdr-handoff/dist/src/cli.js ~/.local/bin/herdr-handoff
```

## Instrukcja użycia

### 1. Utwórz logiczny wątek w katalogu/worktree

```bash
node ~/Code/kstack/packages/herdr-handoff/dist/src/cli.js init --cwd /sciezka/do/repo --provider claude --id demo-thread
```

### 2. Wyślij turę do aktywnego CLI (np. Claude Code)

```bash
node ~/Code/kstack/packages/herdr-handoff/dist/src/cli.js send demo-thread "Sprawdź testy i opisz błędy"
```

### 3. Przełącz się na Codex (pierwsze przełączenie = pełna historia pod budżetem)

```bash
node ~/Code/kstack/packages/herdr-handoff/dist/src/cli.js switch demo-thread --to codex --prompt "Napraw błędy opisane wyżej"
```

### 4. Wróć do Claude Code (wznowienie = wyłącznie delta brakujących tur)

```bash
node ~/Code/kstack/packages/herdr-handoff/dist/src/cli.js switch demo-thread --to claude --prompt "Zrób code review poprawek Codexa"
```

### 5. Sprawdź stan wątku, kursorów i handoffów

```bash
node ~/Code/kstack/packages/herdr-handoff/dist/src/cli.js status demo-thread
```

### 6. Integracja z terminalami `hc` i natywnymi logami sesji

- Otwarcie/wznowienie interaktywnego terminala w `hc` w tym samym katalogu/worktree z etykietami `herdr.thread`, `herdr.provider`, `herdr.native_session`:
  ```bash
  node ~/Code/kstack/packages/herdr-handoff/dist/src/cli.js open demo-thread --provider codex
  ```
- Import strukturalnych tur z natywnego logu JSONL (Claude `~/.claude/projects/.../*.jsonl` lub Codex `~/.codex/sessions/.../rollout-*.jsonl`) bez czytania scrollbacku PTY:
  ```bash
  node ~/Code/kstack/packages/herdr-handoff/dist/src/cli.js sync demo-thread --provider claude --log ~/.claude/projects/.../<uuid>.jsonl
  ```

### 7. Rozstrzyganie niejednoznacznego dostarczenia (`uncertain`)

Jeśli proces CLI zostanie przerwany w trakcie tury i automatyczna sonda natywnego logu (`probeDelivery`) nie może jednoznacznie potwierdzić dostarczenia, `herdr-handoff` odmawia ślepego ponowienia (`ContextHandoffDeliveryUncertainError`, exit code `2`). Po sprawdzeniu sesji można ręcznie rozstrzygnąć status:

```bash
node ~/Code/kstack/packages/herdr-handoff/dist/src/cli.js resolve demo-thread <handoffId> --as delivered
# lub
node ~/Code/kstack/packages/herdr-handoff/dist/src/cli.js resolve demo-thread <handoffId> --as unsent
```

## Konfiguracja

Splicedock URL czyta się z env, a gdy go brakuje, z pliku `${XDG_CONFIG_HOME:-~/.config}/kstack/env` (format `KEY=VALUE`, komentarze `#`):

| Klucz | Znaczenie |
|-------|-----------|
| `KSTACK_SPLICEDOCK_URL` | bazowy URL Splicedock (`?profile=workspace` dopisywane automatycznie) |

Nadpisania specyficzne dla pakietu (mają pierwszeństwo): `HERDR_HANDOFF_SPLICEDOCK_URL`, `SPLICEDOCK_MCP_URL`. Brak wymaganego klucza kończy się błędem wskazującym nazwę klucza i plik.

## Zmienne środowiskowe

- `HERDR_HANDOFF_DATABASE_URL` — connection string do PostgreSQL (rekomendowany backend wielohostowy dla homelab host + laptopa)
- `HERDR_HANDOFF_PG_SCHEMA` — nazwa schematu PostgreSQL (domyślnie `herdr_handoff`, tworzony automatycznie przy pierwszym użyciu)
- `HERDR_HANDOFF_STATE_DIR` — lokalny katalog fallbackowej bazy SQLite WAL (domyślnie `~/.local/state/herdr-handoff/handoff.db`)
- `HERDR_HANDOFF_URL` — opcjonalny adres zdalnego serwera HTTP store
- `HERDR_HANDOFF_TOKEN` — token Bearer dla `herdr-handoff serve` i klienta HTTP
- `HERDR_HANDOFF_HC` — ścieżka do binarki `hc` (domyślnie `~/.local/bin/hc` lub `hc`)
- `HERDR_HANDOFF_CLAUDE_BIN` — binarka Claude Code (domyślnie `claude`)
- `HERDR_HANDOFF_CODEX_BIN` — binarka Codex CLI (domyślnie `codex`)

## Store PostgreSQL (współdzielony między homelab host i laptopem)

Gdy ustawione jest `HERDR_HANDOFF_DATABASE_URL` (lub flaga `--database-url`), `herdr-handoff` używa `PostgresThreadStore`:
- automatycznie tworzy odizolowany schemat `herdr_handoff` z tabelami `threads`, `provider_sessions`, `runs`, `run_items`, `handoffs` oraz indeksami `(thread_id, ordinal)`,
- używa transakcji ACID z blokadą na wierszu wątku (`SELECT ... FOR UPDATE`) oraz monotonicznego `GREATEST(...)` dla kursorów dostarczenia,
- nie wymaga żadnego dodatkowego demona HTTP ani współdzielenia pliku SQLite po NFS — wystarczy ustawić ten sam `HERDR_HANDOFF_DATABASE_URL` na homelab host i na laptopie:

```bash
export HERDR_HANDOFF_DATABASE_URL="postgres://<user>:<pass>@<pg-host>:5432/<db>"
herdr-handoff list
herdr-handoff switch demo-thread --to codex --prompt "Kontynuuję z laptopa"
```

Gdy `HERDR_HANDOFF_DATABASE_URL` nie jest ustawione, narzędzie automatycznie korzysta z lokalnego SQLite WAL (`~/.local/state/herdr-handoff/handoff.db`).

## Automatyczne przejmowanie wątku (Claude Code ↔ Codex)

Zamiast ręcznego `init` / `sync` / `switch`, `herdr-handoff` działa automatycznie w oparciu o katalog roboczy (`cwd`) i natywne hooki **`UserPromptSubmit`** + **`Stop`** (wspierane zarówno przez `~/.claude/settings.json`, jak i `~/.codex/hooks.json`):

1. **Podczas pracy w jednym CLI** — `UserPromptSubmit` nie widzi nowych tur drugiego modelu, więc nic nie wstrzykuje (brak narzutu). Na `Stop` zapisuje zakończoną turę z natywnego logu JSONL do wspólnej bazy (PostgreSQL / SQLite).
2. **Gdy przejdziesz do drugiego CLI w tym samym repo** (lokalnie na homelab host lub z laptopa podpiętego do tego samego Postgresa) i wpiszesz kolejne polecenie:
   - `UserPromptSubmit` automatycznie synchronizuje brakujące tury pierwszego modelu, wylicza pełną historię (przy pierwszym przejęciu) albo **wyłącznie deltę** (przy powrocie) i zwraca `hookSpecificOutput.additionalContext`,
   - `Stop` po zakończeniu tury zatwierdza dostarczenie (`delivered`) i przesuwa kursor `deliveredUpToOrdinal` (bez duplikacji po przerwaniu).

Wygenerowanie gotowej konfiguracji hooków do dopisania w `~/.claude/settings.json` i `~/.codex/hooks.json`:

```bash
node ~/Code/kstack/packages/herdr-handoff/dist/src/cli.js hooks-config
```

Dostępne jest też jednorazowe przejęcie z linii komend (bez hooków):

```bash
node ~/Code/kstack/packages/herdr-handoff/dist/src/cli.js takeover --to codex --cwd . --prompt "Przejmij pracę po Claude"
```

## Współpraca dowolnych agentów (`claude`, `codex`, `agy`, `pi`, `opencode`, własne)

Model danych, baza (PostgreSQL / SQLite) oraz silnik delty są **niezależne od konkretnego CLI** — `provider` może być dowolną nazwą agenta (`claude`, `codex`, `agy`, `pi`, `opencode` itd.). Każdy agent ma własny kursor `delivered_up_to_ordinal` w tabeli `provider_sessions`, więc łańcuch np. `claude → agy → pi → opencode → claude` przenosi przy powrocie wyłącznie brakujące tury ze wszystkich pośrednich agentów w ścisłej chronologii.

Dla agentów bez parsera natywnego logu JSONL (np. `agy`, `pi`, `opencode` lub dowolnego wrappera/MCP) udostępniony jest uniwersalny 2-krokowy protokół CLI:

```bash
# 1. Przed wysłaniem tury — pobierz brakującą deltę (puste wyjście, jeśli brak nowych tur innych agentów)
node ~/Code/kstack/packages/herdr-handoff/dist/src/cli.js prompt-context --provider pi --cwd . --session-id pi-1

# 2. Po zakończeniu tury — zapisz turę do wspólnej bazy i zatwierdź dostarczenie handoffu
node ~/Code/kstack/packages/herdr-handoff/dist/src/cli.js record-turn --provider pi --cwd . --session-id pi-1 \
  --prompt "Napisz testy" --response "Dodano 6 testów, wszystkie przechodzą."
```

## Serwer MCP (do schowania za Splicedock)

`herdr-handoff` udostępnia serwer MCP z 8 narzędziami (`dist/src/mcp-server.js` / binarka `herdr-handoff-mcp`). Domyślnie działa po `stdio`; z `--http --host 0.0.0.0 --port 8080` po Streamable HTTP (tak działa w obrazie kontenera):

- `handoff_list_threads` — lista wątków i kursorów per agent
- `handoff_get_thread` — szczegóły wątku (po `threadId` lub `cwd`)
- `handoff_init_thread` — utworzenie / pobranie wątku dla `cwd`/worktree
- `handoff_get_prompt_context` — automatyczne przejęcie dla dowolnego agenta (`claude`, `codex`, `agy`, `pi`, `opencode`, ...) z budżetem i deltą
- `handoff_record_turn` — zapis zakończonej tury (wraz z `toolResults`) i zatwierdzenie dostarczenia handoffu
- `handoff_switch_and_run` — aktywne przełączenie i uruchomienie `claude`/`codex` (z opcjonalnym `fallbackProvider`)
- `handoff_resolve_delivery` — ręczne rozstrzygnięcie niejednoznacznego dostarczenia (`delivered` / `unsent`)
- `handoff_open_terminal` — otwarcie/wznowienie terminala w `hc` z etykietami wątku

### Wdrożenie w k3s i tryb zdalny (ssh)

W homelabie serwer działa jako kontener (`ghcr.io/kamilrybacki/herdr-handoff`, obraz budowany z `Dockerfile` po tagu `herdr-handoff-vX.Y.Z`), a Splicedock łączy się z nim jako backend `mcp_proxy`. Zmiany w kstack nie trafiają do działającego poda bez nowego obrazu.

Kontener nie ma CLI `codex`/`claude`, więc `handoff_switch_and_run` uruchamia je na zdalnym hoście przez ssh. Prompt idzie na stdin, zdarzenia JSON wracają ze stdout, więc parsowanie jest takie samo jak lokalnie.

| Zmienna | Znaczenie |
|---|---|
| `HERDR_HANDOFF_REMOTE_SSH` | Cel ssh (alias lub `user@host`). Puste lub brak = uruchamianie lokalne. |
| `HERDR_HANDOFF_SSH_BIN` | Binarka ssh (domyślnie `ssh`). |
| `HERDR_HANDOFF_SSH_CONFIG` | Opcjonalny plik konfiguracji ssh (`ssh -F`). |
| `HERDR_HANDOFF_CODEX_BIN`, `HERDR_HANDOFF_CLAUDE_BIN` | Nazwa lub ścieżka CLI (lokalnie lub na zdalnym hoście). |
| `HERDR_HANDOFF_DATABASE_URL`, `HERDR_HANDOFF_PG_SCHEMA` | Wspólna baza PostgreSQL i schemat. |

Zdalnie polecenie to `cd '<cwd>' && PATH="$HOME/.local/bin:$PATH" exec <cli> ...`, więc `cwd` musi istnieć na zdalnym hoście (np. wspólny dysk NAS), a CLI muszą być na nim zalogowane. Klucz ssh i `known_hosts` dostarcza chart helm (sekret z Vault przez ESO), nigdy repozytorium.

Ograniczenia trybu zdalnego: wykrywanie natywnego logu (`findCodexNativeLogPath`) i `probeDelivery` patrzą tylko na dysk poda, więc zwracają konserwatywne „unknown”; identyfikator sesji pochodzi ze zdarzeń JSON. Timeout zabija lokalny ssh, niekoniecznie zdalny proces.

Lokalna definicja backendu (stdio, bez kontenera):

```json
{
  "command": "node",
  "args": ["/path/to/kstack/packages/herdr-handoff/dist/src/mcp-server.js"],
  "env": {
    "HERDR_HANDOFF_DATABASE_URL": "postgres://<user>:<pass>@<pg-host>:5432/<db>",
    "HERDR_HANDOFF_PG_SCHEMA": "herdr_handoff"
  }
}
```
