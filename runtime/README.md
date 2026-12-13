# kstack · planowanie, odbiór i uczenie się z wdrożeń

[Start przez MCP lub CLI](docs/routing.md) · [Katalog rozszerzeń](docs/skills.md) · [Mapa projektu](EXPANSIONS.md)

## Przyjęte decyzje

1. Kstack to przenośny zestaw Agent Skills. Każdy skill działa samodzielnie. Skrypty pomocnicze nie wymagają wspólnego CLI.
2. Agent automatycznie przygotowuje kandydatów na skille. Aktywacja konkretnej wersji wymaga pozytywnej ewaluacji i jawnej zgody użytkownika.
3. Recenzja innego dostawcy jest preferowana przy zwykłych zmianach i obowiązkowa przy wysokim ryzyku. Brak dozwolonego recenzenta w tym drugim przypadku pozostawia zadanie otwarte.
4. **Niezależne skille (4B)** — kplan, kverify i kretro działają bez nadrzędnego skilla i obowiązkowej kolejności wywołań.
5. **Automatyczny dobór trybu** — kplan podaje krótki powód wyboru. Użytkownik może zmienić tryb bez dodatkowego etapu akceptacji.
6. **Wykrywanie na żądanie (6A)** — agent dobiera narzędzie dopiero wtedy, gdy jest potrzebne. Plik konfiguracyjny jest opcjonalny. Agent nie zapisuje wykrytego zestawu narzędzi.
7. **Zakres wiedzy** — po każdej implementacji agent rozróżnia wiedzę projektu (Project), preferencje użytkownika (User) i przenośne procedury (Universal).
8. **Pierwszeństwo aktualizacji** — agent sprawdza istniejące skille i szkice. Nowy skill tworzy tylko dla odrębnej kompetencji.
9. **Próg oparty na dowodach (9C)** — zwykle potrzeba dwóch niezależnych zastosowań. Jedna zweryfikowana procedura o wyjątkowej wartości może wystarczyć do utworzenia szkicu.
10. **Ocena w sześciu wymiarach** — poprawność, kompletność, utrzymywalność, prostota, jakość weryfikacji i zgodność z zakresem. Każdy wymiar otrzymuje PASS, WARN, FAIL lub UNKNOWN oraz uzasadnienie.
11. **Dobór recenzentów** — przy niskim ryzyku preferujemy niezależną recenzję, przy standardowym recenzenta innego dostawcy, przy wysokim wymagamy innego dostawcy i preferujemy dwóch niezależnych recenzentów.
12. **Limit poprawek** — po pierwszej ocenie najwyżej dwie rundy napraw. Brak mierzalnego postępu kończy pętlę wcześniej. Kolejne przeglądy dotyczą poprawek i regresji. Pozostałe propozycje trafiają do backlogu.

[Planowanie](skills/kplan/SKILL.md) · [Rejestr](skills/kplan/references/tracking.md) · [Odbiór](skills/kverify/SKILL.md) · [Retrospekcja](skills/kretro/SKILL.md)
13. **Deklaratywne workflow** — każdy skill może zawierać opcjonalny `blueprint.yaml` z krokami typu `script`, `tool`, `agent` i `human`.
14. **Opcjonalny runtime** — kstack prowadzi stan procesu i wykonuje kod. Obecny harness obsługuje modele, delegację, dostęp do narzędzi i rozmowę z użytkownikiem. Runtime nie wymaga własnego klienta LLM.
15. **Automatyzacja po retrospekcji** — kretro ocenia, które powtarzalne czynności można zapisać jako instrukcję, sprawdzać walidatorem lub w pełni wykonać w kodzie.
16. **Źródła pakietów** — local, Splicedock i Git mają udostępniać wspólny sposób wyboru skilla. Splicedock jest preferowany w środowisku użytkownika.
17. **Pobieranie na żądanie** — klient ma pobierać metadane, instrukcje i pliki w miarę potrzeb. Może pobrać cały pakiet do lokalnego cache indeksowanego przez SHA-256 bez wczytywania całości do kontekstu modelu.
18. **Wersje** — wersja semantyczna i digest. Domyślna polityka compatible dopuszcza zatwierdzone aktualizacje w tej samej wersji głównej. Latest wybiera najnowszą zatwierdzoną wersję, pinned wymaga konkretnego wydania i skrótu. Opcjonalny kstack.lock przypina wybór. Trwający przebieg zachowuje wersję do końca.
19. **Samowystarczalne pakiety** — wspólny kod w repozytorium, wymagane zależności wewnętrzne dołączane podczas budowania. Wymagania środowiskowe, np. Python i PyYAML, deklarujemy osobno.
20. **Ewaluacja przed implementacją** — w Quick wystarczy precyzyjny przypadek i oczekiwany wynik. Standard oddziela nowe zachowania od regresji. Deep dodaje ukryte przypadki, granice i odpowiednie kontrole środowiska docelowego.
21. **Dobór oceniającego** — preferujemy deterministyczny kod, następnie test zachowania w środowisku, niezależny model z rubryką i człowieka do rozstrzygania niejasności. Wymagane recenzje i zgody nadal obowiązują.
22. **Kapsuły dowodowe** — przechowujemy zanonimizowany, wersjonowany zapis przebiegu lokalnie lub w wybranym backendzie. Skrót SHA-256 trafia do osobnego, zaufanego rejestru.
23. **Niezawodność** — przy porównywaniu wersji mierzymy pass@1, pass@k, pass^k, koszt i czas, o ile dostępne. Zwykła implementacja nie wymaga wielokrotnego uruchamiania tego samego zadania.
24. **Werdykty z dowodami** — dla jakościowych kryteriów stosujemy checklisty i uzasadnienie. Liczby służą do raportowania pomiarów.

25. **Monorepo** — wspólne komponenty core, runtime, CLI, integracje i ewaluacja. Skille zachowują własne pakiety dystrybucyjne.
26. **Python i uv** — fundament opcjonalnego runtime i narzędzi wykonawczych.
27. **Kontrakty przed implementacją** — najpierw powstają wersjonowane JSON Schema oraz przykłady wejść poprawnych i błędnych.
28. **Pilotaż na własnym projekcie** — rozwijamy kstack z użyciem jego skilli, od kryteriów akceptacji po retrospekcję.
29. **[Editorial](docs/editorial.md)** — niezależne skille ze wspólnym wejściem kwrite. Prywatne wersjonowane profile autora lub marki łączą reguły Markdown z metadanymi JSON. Głos i prowadzenie argumentu można dobierać osobno. Poprawki tworzą kandydatury do oceny przed zmianą profilu.

Punkty 16–19 opisują projekt dystrybucji. Obecny prototyp korzysta z lokalnych plików. [Plan MVP i zadania Beads](docs/runtime-mvp.md) opisują pierwszy przebieg od załadowania pakietu po raport z weryfikacji.

### Przyjęte decyzje o ocenie wizualnej

29. **Dziewięć typów artefaktów** — [katalog](skills/kprototype/references/artifacts.md) przypisuje rodzaj wizualizacji do pytania, na które ma odpowiedzieć człowiek.
30. **Samodzielny HTML** — domyślnie jeden lokalny plik. Do oceny faktycznych komponentów używamy dostępnego interfejsu projektu.
31. **Informacja zwrotna** — użytkownik może zwrócić plik JSON lub krótką odpowiedź tekstową przypisaną do decyzji i wersji.
32. **Propozycja podczas planowania** — kplan proponuje prototyp, jeśli zobaczenie skutków decyzji ułatwi jej podjęcie.
33. **Odbiór po implementacji** — agent porównuje wynik z zaakceptowanym wariantem na tych samych scenariuszach. Decyzję o odbiorze przypisuje do konkretnej wersji implementacji.

## Model wykonawczy

[Lokalny runtime](docs/runtime.md) wykonuje [zatwierdzony przebieg kverify v1](skills/kverify/blueprint.v1.json). Po `uv sync --frozen` uruchom `uv run --offline --frozen kstack plan`. [Wcześniejszy przykład YAML](docs/examples/kverify/blueprint.yaml) pozostaje materiałem do migracji. Runtime ma stałe powiązania skryptów i warunków dla kverify. Nie interpretuje dowolnego kodu ani wyrażeń z raportów.

| Krok | Kto wykonuje pracę | Co pozwala przejść dalej |
|---|---|---|
| `script` | Runtime uruchamia zatwierdzony skrypt | Kod wyjścia i wynik dla bieżącej wersji |
| `tool` | Harness wywołuje dostępne narzędzie zgodnie z uprawnieniami | Wynik operacji albo jawna informacja o niedostępności |
| `agent` | Harness kieruje zadanie do odpowiedniego modelu | Odpowiedź z dowodami i informacją o wykonawcy |
| `human` | Harness przedstawia użytkownikowi konkretną decyzję | Jawna odpowiedź dotycząca wskazanej wersji |

Przy przekazaniu sterowania runtime zapisuje identyfikator przebiegu, krok, wersję ocenianej zmiany i licznik napraw. Po wznowieniu sprawdza, czy odpowiedź dotyczy tego samego kroku i wersji. Przykładowo recenzja poprzedniego commitu nie zamyka oceny nowego. Wznowienie nie zeruje budżetu i nie powtarza automatycznie operacji o nieznanym wyniku.

## Dystrybucja niezależna od Splicedocka

Nowe case’y i driver Herdr wymagają aktywnego profilu Splicedocka. Lokalny tryb weryfikacji służy do testów i odtwarzania. Przy awarii profilu agent zatrzymuje pracę.

Klient sprawdza dostępne narzędzia i pola odpowiedzi zgodnie z wariantem B.

- Jeśli serwer oferuje `skills__bundle`, pobierz komplet w jednym wywołaniu. Przy przekroczeniu limitu odpowiedzi przejdź do pobierania pojedynczych zasobów.
- Na starszym serwerze klient wymaga `skills__get` i `skills__read`. Sam manifest nie wystarcza do uruchomienia skryptów.
- Przed użyciem sprawdź kompletność, rozmiary i SHA-256 plików względem jednego manifestu. Jeśli serwer udostępnia `bundleDigest`, zweryfikuj go według jego kontraktu. Przy zmianie wersji odrzuć niekompletny zestaw. Nie obchodź odmowy dostępu ani błędu integralności przez inny kanał.

## Pomocnicze skille

[Mapa wszystkich modułów](EXPANSIONS.md) · [Prototypowanie i ocena przez człowieka](docs/hitl.md) · [Interaktywna rezerwacja ostatniej sztuki](docs/examples/hitl/last-unit.html)

Gdy trudno przewidzieć skutki reguły z samego opisu, [kprototype](skills/kprototype/SKILL.md) przygotowuje mały eksperyment dla jednej decyzji. [kvisual-review](skills/kvisual-review/SKILL.md) zbiera ocenę konkretnej wersji, wariantu i kroku. Po przeglądzie kplan zapisuje ustalenia, a kbdd może zamienić je w scenariusze testowe.

### Tworzenie i ocena skilli

| Skill | Kiedy użyć |
|---|---|
| [kskill-creator](skills/kskill-creator/SKILL.md) | Rozstrzyga, czy zmienić istniejący skill, przygotować nowy lub odłożyć pomysł. Przygotowuje przenośne instrukcje. |
| [kblueprint-creator](skills/kblueprint-creator/SKILL.md) | Opisuje kroki workflow i statycznie sprawdza strukturę YAML oraz ścieżki skryptów. |
| [keval-creator](skills/keval-creator/SKILL.md) | Definiuje testy przed zmianą, dobiera sposób oceny i oblicza wyniki niezależnych prób. |

Przykład z katalogu głównego projektu:

```text
uv run --with pyyaml python skills/kblueprint-creator/scripts/validate.py docs/examples/kverify/blueprint.yaml --root skills/kverify
```

### Dokumentacja i odbiór zmian

| Skill | Wynik |
|---|---|
| [kusecase](skills/kusecase/SKILL.md) | Cel biznesowy, aktorzy, reguły, przepływ główny i wyjątki, kryteria odbioru |
| [kbdd](skills/kbdd/SKILL.md) | Scenariusze behawioralne w Gherkinie lub formacie projektu z mapowaniem na kryteria |
| [kadr](skills/kadr/SKILL.md) | ADR z rozważanymi opcjami, konsekwencjami i warunkami ponownego rozpatrzenia |
| [kpr](skills/kpr/SKILL.md) | Tytuł i treść PR/MR na podstawie rzeczywistej zmiany, dowody, ryzyka i sposób wycofania |

Każdy skill respektuje szablony projektu. Przykładowo przypadek UC-001 opisuje eksport faktur, AC1 określa kompletność wyników, a scenariusz z tagiem @AC1 sprawdza eksport z wielu stron. PR/MR wskazuje dokładny wynik tego scenariusza dla ocenianej wersji. ADR powstaje tylko przy istotnej decyzji. Utworzenie szkicu nie publikuje go w zewnętrznym systemie.

### Benchmarki, odtwarzanie i audyt

| Skill | Zastosowanie | Narzędzie |
|---|---|---|
| [kbenchmark](skills/kbenchmark/SKILL.md) | Porównanie modeli, skilli lub harnessów na tych samych przypadkach. Raportuje zyski, regresje i wspólne porażki. | [compare.py](skills/kbenchmark/scripts/compare.py) |
| [kreplay](skills/kreplay/SKILL.md) | Weryfikacja skrótu i odtwarzanie zapisanych odpowiedzi narzędzi bez wywołań sieciowych. | [capsule.py](skills/kreplay/scripts/capsule.py) |
| [kskill-audit](skills/kskill-audit/SKILL.md) | Wyszukiwanie konfliktów, nieaktualnych instrukcji i regresji. Skrypt sprawdza metadane i proste lokalne linki, a agent ocenia znaczenie podobieństw. | [inventory.py](skills/kskill-audit/scripts/inventory.py) |
| [kgrader-creator](skills/kgrader-creator/SKILL.md) | Przygotowanie kodu oceniającego pojedyncze kryterium i zestawu testów. Przykład wykrywa zamianę brakującego ID na duplikat. | [grade_ids.py](skills/kgrader-creator/scripts/grade_ids.py) |

Przykładowy przepływ pracy. keval-creator definiuje zestaw przypadków przed zmianą. kgrader-creator przygotowuje sprawdzenie wyniku. kbenchmark porównuje gotowe serie prób i wskazuje konkretne regresje. kreplay pozwala sprawdzić, jakie odpowiedzi otrzymał agent podczas problematycznej próby. kskill-audit pomaga ustalić, czy problem wynika z konfliktu instrukcji.

Audyt lokalnego katalogu z głównego katalogu repozytorium:

```text
uv run --with pyyaml python skills/kskill-audit/scripts/inventory.py skills
```

## Profilowanie wydajności w QA

[kperf](skills/kperf/SKILL.md) uruchamiamy przy zgłoszeniu spowolnienia, zmianie istotnej ścieżki albo istniejącym budżecie wydajności. kplan ustala porównywalny scenariusz, metrykę, kierunek, jednostkę, liczbę prób i granice tolerancji. kperf wskazuje podejrzane miejsca i sprawdza skutki zmiany. kverify ocenia wymagane budżety, a kbenchmark zestawia koszt i czas ze skutecznością wykonania zadania.

| Źródło | Co wykorzystujemy |
|---|---|
| [Borghei Performance Profiler](https://github.com/borghei/Claude-Skills/blob/main/engineering/performance-profiler/SKILL.md) | Pomiar bazowy, ślad profilera, mała zmiana i ponowny pomiar, rozróżnienie CPU i pamięci |
| [Jobayerarman Performance Profiling](https://mcpmarket.com/tools/skills/performance-profiling) | Liczba wywołań API, koszt blokad i testy na rosnących zbiorach danych |
| [Performance Profiling Specialist](https://mcpmarket.com/tools/skills/performance-profiling-specialist) | Osobne pomiary doświadczenia użytkownika w przeglądarce, w tym LCP, INP i CLS |
| [MengTo Performance Profiling](https://www.ui-skills.com/skills/mengto/performance-profiling) | Dobór pomiaru według objawu w aplikacjach Apple, np. przycięcia, pamięć i energia |

[Dobór narzędzi do platformy](skills/kperf/references/platforms.md) · [Kontrakt i kody wyjścia](skills/kperf/references/budget.md)

```text
python skills/kperf/scripts/budget.py skills/kperf/examples/budget.json skills/kperf/examples/measurements.json demo-r2
```

W przykładzie syntetycznym mediana czasu rośnie ze 100 do 104 ms. Zmiana mieści się w przykładowym limicie 120 ms i tolerancji 10%. Progi są lokalne dla tej próbki. Bez wcześniej uzgodnionego budżetu publikujemy obserwacje bez werdyktu. Wymagany pomiar o nadmiernym rozrzucie lub z innego środowiska daje UNKNOWN i blokuje odbiór. Kalkulator analizuje dostarczone serie. Zebranie wiarygodnych profili pozostaje zadaniem narzędzi danej platformy.

## Powtarzalne bramki jakości

Wzorem [Stripe Minions](https://stripe.dev/blog/minions-stripes-one-shot-end-to-end-coding-agents-part-2) rozdzielamy pracę kodu i modelu. [Przewodnik po pętlach agentowych](https://dev.to/truongpx396/the-agentic-loop-a-practical-field-guide-mnc#5-the-anatomy-of-a-good-loop) podpowiada, aby przed startem ustalić wyzwalacz, aktualne wejścia, zakres pojedynczej akcji, sposób sprawdzenia i moment zakończenia.

1. Przed zmianą ustal kryteria i listę kontroli w [kontrakcie](skills/kverify/examples/contract.json). Dla formatu, lintowania, testów, walidacji schematów i składni scenariuszy wykorzystaj istniejące narzędzia projektu.
2. Dla konkretnej wersji pobierz wyniki z CI lub uruchom zatwierdzone polecenie przez [check.py](skills/kverify/scripts/check.py). Skrypt zapisuje kod wyjścia w JSON. Agent ocenia znaczenie dowodów i kwestie wymagające osądu.
3. [gate.py](skills/kverify/scripts/gate.py) porównuje kontrakt z [raportem](skills/kverify/examples/report.json). Weryfikuje identyfikatory, wersje, wynik kontroli, pokrycie recenzją i budżet napraw. Zwraca ACCEPT, REPAIR, BLOCKED albo STOP.

Próba na dołączonych fikcyjnych danych z katalogu głównego projektu:

```text
python skills/kverify/scripts/gate.py skills/kverify/examples/contract.json skills/kverify/examples/report.json demo-r1
```

Zmiana ostatniego argumentu na `demo-r2` powinna dać BLOCKED. [Szczegóły protokołu](skills/kverify/references/blueprint.md) opisują kody wyjścia i warunki zatrzymania. Do egzekwowania reguł w CI potrzebne jest zaufane źródło kontraktu, wersji, wyników, historii rund i tożsamości recenzentów. Sam JSON nie potwierdza ich autentyczności.

## Jak agent dobiera tryb i integracje

| Tryb | Kiedy | Wynik |
|---|---|---|
| Quick | Mała, dobrze określona poprawka | Zachowanie, ryzyko i test w jednym wpisie |
| Standard | Nowa funkcja w istniejącym projekcie | Krótka runda decyzji, kryteria i zadania |
| Deep | Nowy projekt, migracja lub kosztowna decyzja architektoniczna | Dodatkowo warianty, założenia do sprawdzenia i plan wycofania tam, gdzie ma sens |

Tryb określa szczegółowość planu. Nawet jednolinijkowa zmiana uprawnień wymaga recenzji innego dostawcy.

W granicach uprawnień obowiązuje kolejność od jawnego wyboru użytkownika przez instrukcje projektu i opcjonalne preferencje w `kstack.json` po dostępne narzędzia i mechanizmy lokalne. Agent sprawdza zakres projektu i dostęp. Samo wykrycie narzędzia nie upoważnia do zapisu.

| Potrzeba | Gdy nie skonfigurowano integracji | Gdy skonfigurowana usługa nie działa |
|---|---|---|
| Rozpoznanie kodu i dokumentacji | Wyszukiwanie lokalne, dozwolone źródła publiczne | Użyj dozwolonych źródeł zastępczych i wskaż luki |
| Śledzenie zadań | Lokalny rejestr przy pierwszym zapisie | Zachowaj oczekującą aktualizację z ID zadania |
| Recenzja | Ujawnij samoocenę, jeśli dopuszczona | Sprawdź dozwolonego zastępcę. Brak wymaganej recenzji blokuje zamknięcie |
| Wiedza | Lokalne pliki Markdown | Zachowaj propozycję aktualizacji bez tworzenia drugiej bazy |
| Skille | Odizolowany katalog kandydatów | Pozostaw kandydata bez aktywacji |

## Jak wygląda rozmowa

> **Użytkownik** — Dodaj eksport CSV do listy faktur.
>
> **Agent** — Sprawdziłem listę. Filtr działa na całym zbiorze, tabela pokazuje 20 wyników na stronę.
>
> **1. Eksportuj wszystkie wyniki filtra.** Użytkownik dostanie komplet bez przechodzenia między stronami.  
> **1B** Tylko aktualna strona. Szybciej, ale łatwo pominąć część wyników.  
> **Sprawdzenie** — przy 37 dopasowaniach w pliku będzie 37 wierszy danych.
>
> **2. Przy braku wyników zapisz sam nagłówek.** Importer nadal odczyta format.  
> **2B** Wyłącz przycisk eksportu. Unikniemy pustych plików.
>
> OK przyjmuje widoczne rekomendacje. 2B zmienia tylko punkt 2. ?1 rozwija uzasadnienie.
>
> **Użytkownik** — 2B
>
> **Agent** — Ustalone 2B · otwarte 1. Czy eksport ma obejmować wszystkie strony?
>
> **Użytkownik** — tak

| ID | Zachowanie | Dowód zaplanowany przed implementacją |
|---|---|---|
| AC1 | 37 dopasowań na dwóch stronach, 5 odrzuconych | Porównanie identyfikatorów 37 rekordów w CSV z filtrem, bez duplikatów |
| AC2 | Brak dopasowań | Test interfejsu potwierdza nieaktywny przycisk |
| AC3 | Zachowane dotychczasowe uprawnienia | Test dwóch kont potwierdza izolację danych |

Przykład jest fikcyjny. AC3 wynika z założonej istniejącej reguły dostępu. Pierwsze zadanie dostarcza działający eksport z AC1 i AC3. Drugie obejmuje AC2. Gdy API jest gotowe, oba można wykonywać niezależnie. Kolejność na liście sama w sobie nie tworzy zależności.

**Nowy projekt** — zacznij od użytkownika i pierwszego efektu, np. „Wpisuję rachunek i dostaję jedno przypomnienie dzień przed terminem”. Pierwsza decyzja o urządzeniu może wyeliminować połowę wariantów. Dopiero potem omawiaj działanie offline. Odłóż wybór bazy danych, jeśli jest odwracalny. Przy niepewności technicznej zaproponuj mały eksperyment z warunkiem zakończenia.

**Mała zmiana** — jeśli zachowanie wynika z istniejącego testu, wystarczy jedno zdanie o zakresie i sposób sprawdzenia. **Duża zmiana** — przy migracji lub zmianie publicznego API dołącz wariant wycofania, kryterium przerwania i zapis powodu decyzji. Ograniczenie do trzech propozycji to hipoteza do zbadania. Użytkownik może poprosić o pełną listę.

## Co przejąć z istniejących rozwiązań

| Źródło | Warto zachować | Jak zastosować w kstack |
|---|---|---|
| [Lucas Meijer, lplan](https://github.com/lucasmeijer/lucas-skills/blob/main/skills/lplan/SKILL.md) | Rozpoznanie kodu przed pytaniami, numerowane propozycje, kolejność według wpływu, krótkie odpowiedzi | Skrócić rundę z zalecanych 4–10 propozycji do 1–3. Zachować stałe ID. Odpowiedź 3B nie rozstrzyga 1 i 2. Kosztem bywa dodatkowa runda. |
| [Matt Pocock](https://github.com/mattpocock/skills) | Wspólny słownik, oddzielne spisanie uzgodnień, [zadania obejmujące całą ścieżkę użytkownika](https://github.com/mattpocock/skills/blob/main/skills/engineering/to-tickets/SKILL.md), konfigurowalny tracker | Pogłębiać rozmowę tylko w miejscu sprzeczności. Specyfikację generować z już podjętych decyzji. |
| [Superpowers](https://github.com/obra/superpowers) | Test przed zmianą, weryfikacja wykonania, możliwość przeglądu całej gałęzi | Domyślnie jeden odbiór implementacji. Dodatkowy przegląd po ryzykownym etapie. |
| [OpenSpec](https://github.com/Fission-AI/OpenSpec) | Oddzielna eksploracja problemu i propozycja zmiany | Dobre dla istniejącego produktu. Pokazuj różnicę w zachowaniu. Jeśli OpenSpec już działa, aktualizuj jego artefakty. |
| [GitHub Spec Kit](https://github.com/github/spec-kit) | Oddzielenie wymagań, planu technicznego i zadań | Przydatne przy wielu zespołach i dużych projektach. W małej funkcji wystarczą trzy sekcje jednego wpisu. |
| [Compound Engineering](https://github.com/EveryInc/compound-engineering-plugin) | Zapisywanie rozwiązań po zakończeniu pracy w docs/solutions | Wyszukaj poprzednią lekcję, zanim dodasz nową. Z powtarzalnej procedury przygotuj testowalnego kandydata. |

**Sygnał adopcji.** W odczycie katalogu skills.sh [grill-me](https://skills.sh/mattpocock/skills) miał ok. 1,7 mln instalacji, a [brainstorming i writing-plans](https://skills.sh/obra/superpowers) odpowiednio ok. 465 tys. i 336 tys. To liczniki instalacji, także z paczek. Nie mierzą unikalnych osób, retencji, tempa wzrostu ani skuteczności. lplan jest tu wzorcem interakcji. Nie znalazłem porównywalnego pomiaru jego adopcji.

## Jeden rejestr i ciągłość między sesjami

Opcjonalny kstack.json jest deklaracją odczytywaną przez agenta. Przykład dla projektu po potwierdzeniu powiązania z Beads:

```json
{
  "tracker": {"kind":"beads", "scope":"PROJECT_ID", "fallback":"local"},
  "review": {"cross_provider":"preferred"}
}
```

W trybie auto agent najpierw sprawdza istniejące powiązanie projektu. [Beads](https://github.com/gastownhall/beads) udostępnia gotowe zadania, zależności i atomowe przejęcie pracy. GitHub Issues, Linear lub pliki projektu mogą przechowywać te same informacje. Integracja zależy od narzędzi i uprawnień sesji. Awaria znanego backendu oznacza oczekującą aktualizację powiązaną z ID. Utworzenie drugiego rejestru w takiej sytuacji grozi podwójnym wykonaniem pracy.

Gdy brak skonfigurowanego systemu, [ledger.py](skills/kplan/scripts/ledger.py) tworzy bazę SQLite przy pierwszym add. Polecenia są w [instrukcji](skills/kplan/references/tracking.md). Rejestr sprawdza zależności i przejścia stanów, zapisuje historię. Nie uwierzytelnia wykonawcy, nie ocenia treści dowodów i nie synchronizuje kopii między komputerami. Lokalny plik jest ignorowany przez Git.

## Jak ocenić implementację uczciwie

1. **Przed pracą** zapisz zachowanie, ryzyko, warunki brzegowe i sposób falsyfikacji. Zmiana kryterium wymaga jawnego uzasadnienia. Utrzymaj przypadek kontrolny poza materiałem użytym do implementacji.
2. **Po pracy** zbierz dokładną wersję zmiany, wyniki poleceń, istotne logi i ograniczenia. Dla naprawy pokaż, że ten sam przypadek wcześniej zawodził z właściwego powodu.
3. **Recenzent** otrzymuje wymagania, bazę, zmianę i dowody bez narracji autora. Przykładowo po implementacji przez OpenAI ocenia model Anthropic i odwrotnie, jeśli polityka danych i dostęp na to pozwalają. Przy dwóch recenzentach każdy najpierw wydaje własny werdykt. Zapisz dostawców i wersje oddzielnie. Nie wysyłaj materiałów poza dozwolony zakres.
4. **Spór** rozstrzyga odtwarzalny przykład. Jeżeli test potwierdza liczbę wierszy, a recenzent podejrzewa duplikaty, porównaj zbiór ID i liczność. Brak danych oznacza wynik nieustalony. Po poprawce sprawdź nową wersję. Po dwóch nieskutecznych rundach opisz blokadę.
5. **Raport** rozdziela spełnienie kryteriów od niezależności oceny. Przykład — „AC1 i AC3 potwierdzone, AC2 bez dowodu. Recenzja innego dostawcy niedostępna. Zadanie otwarte”.

Domyślne `preferred` dotyczy zwykłych zmian. Projekt może wymagać recenzji dla wszystkich zmian przez `required`. Przy wysokim ryzyku zawsze obowiązuje `required`, również przy ustawieniu `off`. Przykłady to możliwość utraty danych, zmiana granic dostępu i nieodwracalna migracja. Projekt może rozszerzyć te kryteria. Oceń ryzyko ponownie na podstawie faktycznej zmiany. Jeśli materiałów nie wolno przekazać innemu dostawcy, zachowaj ograniczenia i zgłoś blokadę.

Obecny lokalny skill cross-review zakłada autora Claude i recenzenta Codex oraz przegląda zatwierdzone zmiany. Przy autorze Codex należy ponownie dobrać recenzenta i upewnić się, że oceniana jest cała zmiana. Inny dostawca ogranicza część wspólnych założeń, ale nie gwarantuje obiektywności.

[Groundability, Not Scale Alone](https://arxiv.org/abs/2610.01023) pokazuje na zadaniach programistycznych, że niezweryfikowane dowody mogą jednocześnie zwiększyć wykrywalność błędów i liczbę niesłusznych odrzuceń. [Badanie wpływu etykiety autorstwa](https://arxiv.org/abs/2608.18091) uzasadnia ukrywanie tożsamości autora, choć dotyczyło wyboru ograniczeń narracyjnych. Żadna z tych prac nie ustala uniwersalnie najlepszej pary dostawców.

## Jak agent ma uczyć się po pracy

| Poziom | Co utrwalamy | Przykład dla ADR |
|---|---|---|
| L0 | Obserwacja | W decyzji brakuje rozważanych opcji |
| L1 | Instrukcja | Opisz opcje według wspólnych kryteriów |
| L2 | Walidator | Sprawdź obecność sekcji i unikalność ID |
| L3 | Wykonanie i kontrola wyniku | Wygeneruj indeks ADR i sprawdź jego odnośniki |

Poziom dotyczy pojedynczej czynności. Można pominąć poziomy, jeśli dowody uzasadniają automatyzację. Ocena argumentów w ADR pozostaje zadaniem recenzenta, nawet gdy kod tworzy i sprawdza indeks.

| Obserwacja | Miejsce docelowe |
|---|---|
| Fakt o projekcie | Aktualizacja jednego istniejącego źródła wiedzy |
| Błąd o jednoznacznej reprodukcji | Test regresji |
| Powtarzalna decyzja zależna od kontekstu | Instrukcja z warunkami użycia i wyjątkiem |
| Powtarzalna operacja o mierzalnym wyniku | Skrypt z jawnym wejściem, kodem wyjścia i testami |
| Naprawa bez dowodu | Przypadek do zbadania, bez promocji |

Przykład dla eksportu — jeśli w dwóch różnych zadaniach błąd polegał na pominięciu strony, agent może przygotować kandydata sprawdzającego kompletność wyników. Skrypt porównuje liczności ID w oczekiwanym i otrzymanym zbiorze. Przypadek kontrolny zawiera duplikat zastępujący brakujący rekord. Kontrprzykład to eksport celowo ograniczony do jednej strony. Zachowaj tylko syntetyczne dane.

**Jak wybrać zakres?** Ścieżka do lokalnego eksportera należy do Project. Wyraźna preferencja użytkownika dotycząca formatu raportów we wszystkich projektach trafia do User. Porównanie liczności identyfikatorów może trafić do Universal po sprawdzeniu na innym lub syntetycznym przykładzie. Zanim rozszerzysz zakres, usuń prywatne dane także z metadanych i kodu. Zakres Universal nie upoważnia do publikacji.

**Kiedy wystarczy jeden przypadek?** Pierwsze użycie zwykle daje obserwację. Ponowienie tego samego testu nie stanowi drugiego zadania. Wcześniejszy szkic wymaga uzasadnienia, np. test odtworzył poważną utratę danych i potwierdził, że procedura ją wykrywa. Sama deklaracja ryzyka nie wystarcza.

Agent najpierw sprawdza, czy wystarczy poprawić instrukcję, dodać materiał pomocniczy albo skrypt. Jeśli skill już obsługuje przypadek, wystarczy dołączyć dowód. Szkic powstaje poza katalogiem aktywnych skilli. Wcześniejsze utworzenie szkicu nie zwalnia z ewaluacji, niezależnej recenzji ani zgody użytkownika na aktywację konkretnej wersji.

### Co rzeczywiście wspierają badania

- [Code as Agent Harness](https://arxiv.org/abs/2605.18747) porządkuje rolę kodu w działaniu, pamięci, koordynacji i weryfikacji. To przegląd. W prototypie SQLite pilnuje stanów, a model interpretuje intencję.
- [EvoSkill](https://arxiv.org/abs/2603.02766) generuje i poprawia skille na podstawie porażek, a selekcję opiera na oddzielnych przykładach walidacyjnych. Wagi modelu pozostają stałe.
- [Skill-V](https://arxiv.org/abs/2610.11781) sprawdza granice zastosowania i regresje przy zmianie biblioteki. Wyniki dotyczą ALFWorld i WebShop. Przeniesienie na repozytoria wymaga własnego pomiaru.
- [Agent Skill Evolution](https://arxiv.org/abs/2610.04832) wykazało, że przy samodzielnym wyborze skilla cztery badane agenty zachowały średnio 51% poprawy wykonania wymaganej czynności. Dlatego sprawdzaj osobno wybór skilla i skuteczność po załadowaniu.
- [S-Code, 4 grudnia 2026](https://arxiv.org/abs/2612.07455) wyprowadza lekcje z przejścia od błędu do zaliczonego testu. Na zadaniach powtarzalnych autorzy raportują poprawę o 10,6 i 12,0 punktów procentowych przy dwóch budżetach wywołań. Korzyści malały przy dalszym transferze. To najmocniejsza przesłanka za pilotażem na własnych powtarzających się zadaniach.

To celowy przegląd dokumentacji i preprintów. Wyniki liczbowe pochodzą z raportów autorów. Nie odtwarzano ich tutaj. Format oparto na [Agent Skills](https://agentskills.io/specification), [dokumentacji Codex](https://developers.openai.com/codex/skills/) i [Claude Code](https://code.claude.com/docs/en/skills). Mechanizmy wywołania zależą od hosta. Sam plik SKILL.md nie zapewnia wykonania po każdej sesji.

## QA i ewaluacja na podstawie ECC

| Praktyka ECC | Zastosowanie w kstack |
|---|---|
| [Eval Harness](https://github.com/affaan-m/ECC/blob/main/skills/eval-harness/SKILL.md) | Przed zmianą oddziel testy nowej funkcji od zachowań, które muszą pozostać sprawne. Oceniaj stan końcowy kodem, modelem lub przez człowieka. |
| [Quality Gate](https://github.com/affaan-m/ECC/blob/main/commands/quality-gate.md) | Po edycji uruchom tanią kontrolę pliku, np. formatowanie. Pełny odbiór dotyczy całej zmiany. |
| [Verification Loop](https://github.com/affaan-m/ECC/blob/main/skills/verification-loop/SKILL.md) | Oddziel wyniki lokalne, CI i odbiór na środowisku docelowym. Niepotwierdzony wymagany odbiór pozostawia pracę otwartą. |
| [Learn Eval](https://github.com/affaan-m/ECC/blob/main/commands/learn-eval.md) | Sprawdź dowody i pokrywanie się instrukcji przed utworzeniem skilla. Uzasadnij wybór bez sumowania subiektywnych ocen. |

**Przykład pomiaru** — dla jednego przypadku i trzech niezależnych prób FAIL, PASS, PASS otrzymujemy pass@1 = 0/1, pass@3 = 1/1 i pass^3 = 0/1. Agent potrafi wykonać zadanie, ale nie robi tego niezawodnie. Naprawy w tej samej sesji są częścią jednej próby. [Kalkulator](skills/keval-creator/scripts/metrics.py) odrzuca brakujące i nadmiarowe wyniki. [Format danych](skills/keval-creator/references/trials.md) opisuje założenia. Progi jakości należy dobrać do ryzyka i liczby przypadków.

**Kapsuła v1** — [format i przykład](skills/kreplay/references/capsule.md) obejmują wersje, środowisko, kontrakt, uporządkowane wywołania i wynik. Katalog `.kstack/runs/` jest wyłączony z Git. Przed zapisem usuń dane wrażliwe. Skrypt nie anonimizuje danych automatycznie. Replay wymaga osobnego skrótu i pełnej zgodności żądań. Odtwarza odpowiedzi narzędzi, bez ponownego uruchamiania modelu. [CLI ECC](https://github.com/affaan-m/ECC/blob/main/scripts/eval-harness.js) rozróżnia sprawdzanie zapisanych dowodów i wykonanie kandydata. W sprawdzonej wersji blokuje wykonanie bez izolacji. Skrypt check.py w kstack służy wyłącznie do zaufanych poleceń.

## Pilotaż i ograniczenia

Na początek porównaj 12 opisów prac, po cztery nowe projekty, funkcje i naprawy. Dla każdego uruchom w świeżych sesjach lplan, dotychczasowy proces i kplan. Zachowaj ten sam model, repozytorium i budżet. Rotuj kolejność. Przygotuj z góry odpowiedzi na pytania oraz ukryte przypadki odbioru. Mierz medianę czasu użytkownika, liczbę rund, pominięte wymagania i decyzje cofnięte po rozpoczęciu implementacji. Krótszy dialog wygrywa tylko przy zachowanej jakości.

Osobno daj recenzentom te same poprawne i celowo wadliwe zmiany. Porównaj samokontrolę, świeżą sesję tego samego modelu oraz innego dostawcę. Raportuj wykryte wady, fałszywe alarmy i odsetek nierozstrzygniętych przypadków. Dla skilli porównuj poprzednią i nową wersję zgodnie z [procedurą Agent Skills](https://agentskills.io/skill-creation/evaluating-skills). Przy małej próbie pokazuj też liczby bezwzględne.

**Stan prototypu.** Siedemnaście niezależnych skilli w języku angielskim. Do próby wystarczy wskazać agentowi ścieżkę do SKILL.md. Pełne testy z lokalnym Chrome uruchamia się przez `uv run --with pyyaml --with playwright python -m unittest discover -s tests -v`. Plan MVP zapisano w Beads. Nie skonfigurowano automatycznych wywołań hosta ani egzekwowania wyniku w CI. Nie przeprowadzono rzeczywistego porównania dostawców. Tworzenie kandydatów jest instrukcją dla agenta.

