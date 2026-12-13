# Uruchamianie case’ów przez Splicedock

## Instalacja

1. Rozpakuj ZIP. Na serwerze umieść katalog `skills/` pod `/srv/kstack/skills` w trybie tylko do odczytu. Do konfiguracji dołącz wpisy z `profile.fragment.yaml`. Zachowaj istniejące katalogi i uprawnienia. Przykład udostępnia tylko API skilli. Do pracy z trackerem, dokumentacją czy GitHubem zachowaj odpowiednie narzędzia w tym samym profilu. Przypisz klientowi dostęp do profilu zgodnie z zasadami instancji.
2. Na hoście agenta w środowisku Python 3.11+ zainstaluj oba pliki wheel z katalogu runtime. W katalogu rozpakowanego ZIP wykonaj `python -m pip install runtime/kstack_core-0.1.0-py3-none-any.whl runtime/kstack-0.1.0-py3-none-any.whl`. Zależności Pythona wymagają dostępnego indeksu lub pamięci podręcznej.
3. Dla procesu mostka ustaw `KSTACK_MCP_URL` na pełny endpoint MCP profilu. Wymagany jest HTTPS poza localhost. Jeśli profil wymaga autoryzacji, wstrzyknij `KSTACK_MCP_TOKEN` z menedżera sekretów. Nie umieszczaj go w projekcie, promptach ani w argumentach.
4. Podłącz hostowi Splicedock oraz serwer stdio z `mcp.fragment.json`. Użyj pełnej ścieżki do zainstalowanego programu kstack, jeśli host nie dziedziczy PATH. Uruchom w katalogu projektu albo przekaż `--root /ścieżka/projektu` przed `serve`. Włącz treść `AGENTS.fragment.md` do instrukcji startowych hosta. Nie zastępuj instrukcji projektu. Agent nie potrzebuje dostępu do repozytorium kstack.
5. Sprawdź, czy `skills__list` pokazuje kstack i potrzebne moduły. Porównaj manifesty z zaufaną kopią `pins.json` przy wdrażaniu. Runtime sprawdza integralność transferu i przypina wersję skilla od pierwszego użycia w danym przebiegu. Plik pins nie jest podpisem wydawcy ani automatyczną listą zaufania.

## Pętla hosta

Wywołaj `kstack_case` z unikalnym `run` i celem `goal`. Odpowiedź zawiera bieżące polecenie i `request`. Gdy host przekazuje zadanie podwykonawcy, zachowuje ten sam identyfikator i zasady źródeł. Przykładowa trasa dla „zaimplementuj eksport” to kplan → kimpact → kcontext → kimplement → ktest → kverify → kretro. Router rozpoznaje nazwy i frazy PL/EN. Przy braku dopasowania zaczyna od kdiscovery. Plan jest ustalany na starcie.

- `kstack_find` szuka narzędzi aktywnego profilu. Dokładna nazwa zwraca schemat. Host wywołuje narzędzie bezpośrednio przez ten sam profil. Grupuj powiązane operacje przez Code Mode, jeśli dostępny.
- `kstack_resource` przyjmuje run i path bieżącego skilla. Korzysta z tego samego pakietu. Brak dostępu lub błędna wersja zatrzymują pracę. Nie próbuj pobierania przez Git, shell, URL ani inny profil.
- `kstack_step` przyjmuje run i obiekt reply. Przekaż w nim oryginalny obiekt request bez zmian, status PASS, FAIL, DENIED lub UNKNOWN i niepusty tekst evidence z odniesieniem do wyniku. Zapisuj identyfikator dostawcy jako provider. Dla narzędzia podaj tool. Dla akceptacji człowieka wymagane są actor i approved=true. Dla kverify wymagane są gate.action=ACCEPT, gate.cross_provider_pass=true oraz simulation=false. Host odpowiada za autentyczność tych danych. Sam JSON nie dowodzi niezależności oceny.
- Kontynuuj zwrócony krok. Po utracie odpowiedzi użyj `kstack_next` z run. Nie powtarzaj operacji z efektem ubocznym. Zakończ przy COMPLETE, STOP lub BLOCKED. W razie błędu sprawdź stan przed wznowieniem.

## CLI

```sh
kstack route "zaimplementuj eksport"
kstack flow export-01 "zaimplementuj eksport"
kstack next export-01
kstack advance export-01 reply.json
kstack inspect export-01
```

Pierwsza komenda pokazuje podgląd z metadanych instalacji. Flow pobiera router przez MCP. Plik reply.json zawiera sam obiekt reply. Stan trafia do .kstack/flows.sqlite3. Chroń go jak dane projektu. Własny przebieg podaj przez `flow RUN GOAL --blueprint plan.json --flags flags.json`. Schemat v1 obsługuje agent, tool, human i script. Warunek when wymaga jawnej flagi logicznej. Skrypty assert-pass i assert-distinct korzystają z wcześniejszych wyników. Automatyczna trasa dopuszcza do dwóch poprawek i zatrzymuje się wcześniej przy powtórzeniu tego samego dowodu błędu.

Mostek prowadzi hosta przez kolejne kroki. Nie wywołuje sam modeli ani nie zatwierdza publikacji. Aby wymusić drogę przez MCP także poza runtime’em, ogranicz uprawnienia hosta do narzędzi, sieci i katalogów. Instrukcje startowe same nie izolują agenta. Wykonanie integracji z konkretnymi modelami opisuje [driver Herdr](herdr.md).

## Budowanie z repozytorium przez utrzymującego

Po `uv sync --frozen` użyj `uv run --offline --frozen python -m tools.pack dist/nowe-wydanie` z nowym katalogiem docelowym i `uv build --wheel --all-packages --out-dir dist/nowe-wydanie/runtime`. Dołącz ten dokument i instrukcję Herdr. Przy aktualizacji zakończ otwarte przebiegi przed podmianą pakietów lub zachowaj ich wersje na czas migracji.
