# Lokalny przebieg z agentami Herdr

Najpierw skonfiguruj [połączenie ze Splicedockiem](routing.md) przez `KSTACK_MCP_URL` (obsługuje parametr `?profile=workspace`) oraz token profilu `KSTACK_MCP_TOKEN`, gdy wymagany. Driver pobiera router kstack i instrukcje przez aktywny profil. Sam interfejs `kstack_case` nie uruchamia agentów Herdr.

Pole goal opisuje zadanie bez nazw skilli. Adapter TypeScript obsługuje trasę kplan → kimpact → kcontext → kimplement → ktest → kverify → kretro. Inne trasy zatrzymują się przed startem autora. Host rejestruje zakres, kryteria i testy w scope.json, zapisuje zdarzenia w .kstack/flows.sqlite3 i końcowy stan w case.json. Przekazuje autorowi i recenzentowi wyłącznie instrukcje potrzebne w ich rolach. Każdy autor ma tymczasową bazę sesji OpenCode. Nie ma potrzeby wskazywania agentom ścieżek do repozytorium skilli.

Uruchamiaj na hoście Linuksa z zaufanym checkoutem, zainstalowanymi zależnościami projektu i działającym Herdr. Dodaj do PATH hc, node, opencode, claude i uv. Obaj dostawcy muszą mieć dostęp do przekazywanych fragmentów kodu. Konta CLI muszą być już skonfigurowane. Nie używaj dla danych wrażliwych, zmian uprawnień, projektów niezaufanych ani zadań wymagających zatwierdzenia przez człowieka.

```sh
uv run --offline --frozen kstack discover /path/to/project
uv run --offline --frozen kstack herdr job.json
```

Przykład job.json z automatycznym zastosowaniem zmian i testami integracyjnymi

```json
{
  "project": "/path/to/project",
  "id": "example-01",
  "goal": "Zaimplementuj walidację nazw komponentów A2UI",
  "files": [
    "src/domain/a2ui/names.ts",
    "src/domain/a2ui/names.test.ts",
    "src/domain/a2ui/catalog.test.ts"
  ],
  "apply": true,
  "integration": [
    "src/domain/a2ui",
    "src/components/dle/a2ui-panels.test.tsx"
  ],
  "criteria": {
    "AC1": "componentNameProblem for names starting with @ (including @ alone and @Button) must mention the supplied name, reserved @ prefix and A2UI envelope fields in English.",
    "AC2": "Preserve valid names, UAX #31 rejection for other invalid identifiers, Surface and __proto__ reserved errors and isValidUax31Identifier. Add focused Vitest regressions."
  }
}
```

Identyfikator przebiegu jest jednorazowy. Bez `apply: true` polecenie kończy się po ocenie kopii. Wybierz istniejące pliki TS/TSX w src, w tym przynajmniej jeden test .test.ts lub .test.tsx. Zależności i dane testowe z src trafiają do katalogu roboczego kontroli. Agent i recenzent dostają wyłącznie zadeklarowany zakres oraz wyniki kontroli. Nie obsługujemy usuwania i tworzenia plików ani zmian w wielu repozytoriach.

## Integracja po recenzji

Przy `apply: true` podaj w integration niepustą listę ścieżek do testów lub katalogów pod src. Uruchom w katalogu głównym repozytorium Git z czystymi plikami docelowymi. Runtime porównuje je ponownie z bazą przed zastosowaniem change.patch. Po ACCEPT z niezależnym przeglądem uruchamia Vitest w docelowym projekcie. Każdy filtr wymaga co najmniej jednego zaliczonego testu. Sprawdź końcowy status CLI oraz delivery.json. Sama pozytywna recenzja i replay dotyczą kandydata.

Niepowodzenie testów lub limit 300 sekund powoduje BLOCKED i próbę odwrócenia tylko własnych zmian. Jeśli ktoś w międzyczasie zmienił plik, jego wersja zostaje na miejscu, a ścieżka trafia do conflicts. W razie przerwania procesu po zapisie apply.claim bez delivery.json porównaj stan projektu z base i candidate przed kolejną próbą. Nie ma gwarancji atomowości przy awarii procesu. Polecenie nie tworzy commita ani nie publikuje zmian. Wyniki Vitest i diagnostyka pozostają w vitest.json i vitest.stderr.

## Wybór kontroli

- discover odczytuje manifest, nazwy plików konfiguracji i deklaracje narzędzi. Nie uruchamia skryptów npm. Brak lokalnej wymaganej zależności blokuje przebieg. Dla projektu Python rozpoznaje pyproject.toml i katalog tests. Python korzysta z dotychczasowej ścieżki start/resume. Wykonanie pytest pozostaje po stronie harnessu.
- Wariant TypeScript używa kompilatora projektu do analizy składni TS/TSX, bez pełnego sprawdzenia typów. Vitest musi wykonać testy. ESLint i Prettier są wymagane po ich wykryciu. Profile są zaimplementowane w kstack/project.py i korzystają ze wspólnej przypiętej sekwencji kverify. Plik spec z polem language ustawionym na typescript musi wskazywać zaufany bezwzględny project.
- Driver Herdr obsługuje standardowe ryzyko i wymaga niezależnej recenzji. OpenCode Go z DeepSeek edytuje kopię. Claude Sonnet ma wyłączone narzędzia, otrzymuje kod bazowy, kandydata, kryteria i wyniki. Każda ocena ma własny dowód. Bez zgodnej rewizji, odrębnego dostawcy i wymaganych ocen bramka nie akceptuje zmiany.
- Jest to izolacja plików roboczych. Testy, konfiguracje i zależności wykonują się z uprawnieniami użytkownika. Nie jest to sandbox. Zgody na korzystanie z usług modeli i na wykonanie kodu muszą obejmować konkretne repozytorium.

## Dowody i zatrzymania

W .kstack/runs/ID znajdziesz plan, identyfikatory terminali, wynik procesów, bazę runtime.db, wyniki kontroli, decyzje, katalog bundle oraz receipt.json. Chronić jak kod prywatny. Przenieś digest do osobnego rejestru. Replay nie kontaktuje się z modelami.

REPAIR przy błędzie formatowania uruchamia Prettier i powtarza kontrole z nową recenzją w ramach limitu. Inne naprawy wymagają osobnego działania. Przy niepewnym stanie agenta sprawdź jego terminal i pliki claim/exit. Driver nie ponawia automatycznie całego zlecenia. Nie usuwaj katalogu w celu obejścia blokady. Stan kroku po starcie runtime odczytasz przez kstack --db .kstack/runs/ID/runtime.db status ID.
