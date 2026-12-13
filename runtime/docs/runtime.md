# Lokalny runtime kstack

Uruchamiaj polecenia z katalogu projektu. Wymagany jest Python od 3.11 oraz uv. Pierwsze przygotowanie środowiska może pobrać zależności. Poniższe wywołania CLI po instalacji działają bez sieci.

```sh
uv sync --frozen
uv run --offline --frozen kstack plan
uv run --offline --frozen python -m pytest tests -q
uv run --offline --frozen python tools/pilot.py .kstack/runs/proba-01
```

Pilot wymaga nowego katalogu. Zapisuje tam odpowiedzi testowe, wyniki, bazy SQLite i zapieczętowane pakiety dowodowe. Każde wywołanie CLI jest świeżym procesem. Dla każdej z dwóch prób sprawdza poprawne przejście, blokadę po braku serii, odrzucenie starej odpowiedzi, wznowienie oraz odtworzenie i wykrycie podmiany zapisu. Oceniany katalog to kod `kstack/`. Adapter podaje syntetyczne metryki, ocenę i zgodę. Faktycznie uruchamiane są kontrola składni, kperf i kverify. To próba działania mechanizmu. Nie daje zgody na wydanie. Pomiary samego runtime w `samples.json` są rzeczywiste.

Dla późniejszej rewizji wykonaj `uv run --offline --frozen python tools/pilot.py .kstack/runs/proba-02 --baseline .kstack/runs/proba-01`. Porównanie różnych rewizji używa kperf i kbenchmark. Brak zgodności środowisk, niestabilna próba albo powtórzenie tej samej rewizji blokują wniosek o wydajności. Wynik doboru próby znajduje się w [kryteriach](runtime-acceptance.md).

## Kontrakt operatora

Plik `spec` to lokalne, niewersjonowane wejście polecenia start. Pole `contract` podlega regułom verification-report v1. Schemat evaluation v1 opisuje osobny zestaw przypadków i metryk. CLI nie przyjmuje tego zestawu jako spec. W trybie symulacji ustaw `"simulation": true`. W raporcie flaga `run.simulation` oznacza syntetyczne odpowiedzi nawet przy wyniku PASS. Do odbioru wydania wymagaj jawnego `false` i potwierdzonego pochodzenia dowodów.

Poniższy przykład zakłada zaufany kod i rzeczywiste dowody. Zastąp identyfikatory zatwierdzonymi danymi. Trzymaj pliki robocze poza ocenianym katalogiem, np. w `.kstack/runs/`. Nie dodawaj tam plików źródłowych podlegających ocenie.

```json
{
  "base": "base-revision",
  "approval": true,
  "contract": {
    "author": {"provider": "provider-id", "model": "model-id"},
    "criteria": ["AC1"],
    "checks": ["syntax", "unit"],
    "risk": "standard",
    "policy": "required"
  }
}
```

Aby wymagać kperf, dodaj `performance` do checks oraz obiekt `budget` obok contract. Użyj [formatu kperf](../skills/kperf/examples/budget.json) z check równym performance. Zgodny zestaw [pomiarów](../skills/kperf/examples/measurements.json) wstaw w odpowiedź narzędzia. Dla próby syntetycznej zobacz [adapter](../kstack/adapter.py).

```sh
uv run --offline --frozen kstack start job-01 kstack .kstack/runs/spec.json
uv run --offline --frozen kstack status job-01
uv run --offline --frozen kstack resume job-01 .kstack/runs/response.json
uv run --offline --frozen kstack export job-01 .kstack/runs/evidence-01
uv run --offline --frozen kstack replay .kstack/runs/evidence-01 DIGEST
```

1. Plan odczytuje przypięte lokalne manifesty kverify i kperf. Start zapisuje wersję, identyfikator, digest pakietu, wymagania i rewizję. Rewizja to skrót ścieżek i zawartości plików. Pomija katalogi narzędzi wymienione w [engine.py](../kstack/engine.py). Używaj osobnego katalogu kandydata bez linków. Nie zmieniaj go w trakcie oceny.
2. Przy WAITING harness odsyła JSON z całym polem `request` otrzymanym z CLI oraz polem `result`. Każda odpowiedź zużywa jedno żądanie. Odpowiedź ma dotyczyć etapu implementation. Błąd powiązania pozostawia żądanie aktywne. Powtarzaj resume z nową odpowiedzią aż do decyzji.
3. Dla `tool` podaj w result pola `permitted`, `risk`, `criterion`, `dimension`, opcjonalnie `checks` i `measurements`. Słowniki ocen i dodatkowe kontrole mają strukturę z [raportu kverify](../skills/kverify/examples/report.json). W result nazwą słownika kontroli jest checks. Wpisy wiąż z revision zwróconą przez runtime. Identyfikatory syntax i performance są zastrzeżone. Syntax sprawdza składnię Pythona bez importowania kodu. Pozostałe kontrole, np. rzeczywiste testy jednostkowe, uruchamia zaufany harness.
4. Dla `agent` podaj `permitted` i `reviews` z raportu. Przy high albo required niezbędny jest niezależny recenzent z innym modelem i od innego dostawcy. Harness odpowiada za potwierdzenie tożsamości i pochodzenia dowodów. Runtime nie kontaktuje się z usługami modeli i nie uwierzytelnia recenzentów.
5. Dla `human` podaj `permitted`, `decision` i `evidence`. Jedynie accept ze wskazaniem dowodu potwierdza odbiór. Zgoda na prototyp nie obejmuje implementacji. Brak uprawnienia oznacz przez `{"permitted":false}`.
6. REPAIR uprawnia do zmiany kandydata i wywołania `kstack repair job-01`. Ta sama rewizja, brak zmniejszenia zbioru błędów lub wyczerpanie dwóch napraw kończy się STOP. Naprawa zachowuje poprzednie dowody i wymaga nowych wyników. Rejestr jest domyślnie w `.kstack/runs/runtime.sqlite3`. Opcję `--db ŚCIEŻKA` podaj przed podkomendą. Nie współdziel bazy między maszynami na niesprawdzonym systemie plików.
7. Po przerwaniu między krokami użyj `kstack continue job-01`. Zapis przed uruchomieniem skryptu chroni przed ponowieniem. Jeżeli nie ma wyniku, status zwróci BLOCKED. Najpierw ustal skutek działania poza runtime. Nie uruchamiaj kolejnego przebiegu, dopóki wynik pozostaje niepewny. Kody wyjścia to 0 dla powodzenia lub oczekiwania, 1 dla REPAIR, 2 dla blokady lub błędu i 3 dla STOP. Odczytuj też pole status, zwłaszcza przed decyzją o wydaniu.

## Zaufanie i dowody

Jeśli resume zwróci REJECTED (kod 2), żądanie nadal czeka na poprawną odpowiedź. Sprawdź aktualny status przed ponowieniem. Po przerwaniu skryptu w stanie EXECUTING bieżącego identyfikatora nie można odblokować. Po ręcznym ustaleniu skutków można rozpocząć nowy przebieg.

Zainstalowany runtime, jego zatwierdzony skrót, lokalny rejestr oraz harness są częścią granicy zaufania. Manifest obejmuje zadeklarowane zasoby. Runtime nie wykonuje dodatkowych plików, poleceń z odpowiedzi ani dowolnego YAML. Weryfikuje bajty przed uruchomieniem, a następnie wykonuje ich zweryfikowaną kopię. Po przeglądzie celowej zmiany pakietu maintainer może jawnie uruchomić `uv run python tools/pin_local.py`. Sprawdź zmianę manifestów, kstack.lock i kstack/trust.py przed akceptacją. Polecenie nie jest sposobem obchodzenia nieznanej zmiany.

Po eksporcie zachowaj zwrócony digest w niezależnym, zaufanym rejestrze. Prywatny raport może zawierać teksty dowodów. Kapsuła i ślad używają projekcji ze skrótami. Nie publikuj całego katalogu. Replay wymaga digestu oryginalnego zestawu i nie wywołuje operacji. Druga ścieżka weryfikacji to `python skills/kreplay/scripts/capsule.py replay KATALOG/trace.json TRACE_DIGEST KATALOG/requests.json`. Pliki SQLite zawierają oryginalne odpowiedzi. Nie synchronizuj ich ani prywatnych profili.

[Wyniki pilotażu i retrospekcja](runtime-results.md) · [Plan MVP](runtime-mvp.md)
