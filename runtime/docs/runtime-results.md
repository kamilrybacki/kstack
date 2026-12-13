# Odbiór lokalnego runtime kstack

Sprawdzono [kryteria AC1–AC7](runtime-acceptance.md) na lokalnym pakiecie kverify z zależnością kperf. Oceniana rewizja katalogu `kstack/` to `d926bcbd12921cf7b9b9304d075f75e11e25960e32bb6b7d64c59e96072914e5`. Skrót dotyczy zawartości katalogu, a nie historii Git.

## Co sprawdziliśmy

- Na Windowsie oraz w czystej instalacji na Linuksie przeszło po 55 testów i 72 podtesty. Po instalacji plan zadziałał offline bez utworzenia rejestru. Zmiana pakietu, także z podmienionym lokalnym lockiem, uniemożliwia start.
- [Testy runtime](../tests/test_runtime.py) obejmują równoczesne wznowienia dwóch procesów, odrzucenie odpowiedzi z innego etapu, zmianę rewizji, brak recenzji, timeout, przerwanie po zarezerwowaniu kroku i dwie naprawy. Przy braku postępu końcowa decyzja STOP zachowuje pierwotną rekomendację skryptu w historii.
- [Pilot](examples/runtime/final/results.json) używa rzeczywistych skryptów i nowych procesów CLI. Zestaw odpowiedzi narzędzia, recenzenta oraz człowieka jest syntetyczny. Komplet dowodów dał dwa razy ACCEPT. Brak serii dla obowiązkowego pomiaru dał dwa razy BLOCKED. W obu scenariuszach odrzucenie starej odpowiedzi zachowało oczekujące żądanie. Replay nie wykonał operacji. Zmiana jednego bajtu została wykryta we wszystkich czterech próbach.
- kbenchmark porównał [bazę](examples/runtime/base/batch.json) z [kandydatem](examples/runtime/final/batch.json). Obie wersje spełniły oczekiwania 2/2 razy dla każdego przypadku. PASS w przypadku regresyjnym oznacza prawidłowe zatrzymanie. Dwa przypadki nie wystarczą do porównania jakości modeli.

## Odtworzenie

Po [instalacji](runtime.md) wykonaj z katalogu projektu poniższe polecenia. Skróty odnoszą się do przykładowych pakietów z danymi testowymi. W rzeczywistym procesie trzymaj potwierdzenie poza katalogiem dowodów.

```sh
uv run --offline --frozen kstack replay docs/examples/runtime/final/pass-0/bundle f94131b82dbd2cacf386a026388e41430064879438e5bae219b3d14541d0313d
uv run --offline --frozen kstack replay docs/examples/runtime/final/unknown-0/bundle 11183687d4403bbae44dea95e11a7610e4c77445e5c7b78fb91a67f8a8483aa1
uv run --offline --frozen python skills/kbenchmark/scripts/compare.py docs/examples/runtime/final/suite.json docs/examples/runtime/base/batch.json docs/examples/runtime/final/batch.json --k 2
```

Powtórzenie pilotażu generuje nowe identyfikatory żądań i czasy. Porównuj decyzje i liczbę skutków. Porównania czasów wymagają własnej bazy z tego samego środowiska. W zestawie nie ma baz SQLite ani surowych odpowiedzi.

## Pomiary rzeczywiste

Windows, Python 3.12.10. [Baza](examples/runtime/base/samples.json) i [pomiar końcowy](examples/runtime/final/samples.json) obejmują po 7 serii po 10 wywołań wewnątrz procesu. Oddzielny pomiar planu w nowym procesie wyniósł odpowiednio 348 i 345 ms.

| Operacja | Mediana bazowa | Mediana końcowa | Limit | kperf |
|---|---:|---:|---:|---|
| Odczyt i weryfikacja pakietu | 16,857 ms | 16,166 ms | 100 ms | PASS |
| Odczyt stanu oczekującego | 0,961 ms | 0,608 ms | 100 ms | PASS |

Odczyt stanu mierzy część kosztu wznowienia. Nie obejmuje wykonania skryptu, odpowiedzi agenta ani pełnego czasu polecenia resume. Przy tym rozrzucie i liczbie prób wyniki potwierdzają zmieszczenie się w budżecie. Nie przesądzają o przyspieszeniu.

## Niezależny przegląd i retrospekcja

DeepSeek w Herdr przejrzał kontrakty, a następnie kod runtime przygotowany przez Codex. Przegląd dotyczył wersji roboczej. Wprowadzono kontrole unikalności identyfikatorów, formatu URI i czasu oraz spójności raportu. Po przeglądzie runtime dodano oznaczenie symulacji w raporcie, rozróżnienie REJECTED i BLOCKED, czytelny powód zmiany rewizji i spójny wynik STOP. Udokumentowano lokalne wejście spec. Po poprawkach powtórzono testy i pilotaż. Nie było niezależnej akceptacji końcowej rewizji do wydania.

W kolejnych przebiegach zachowujemy trzy reguły. Raport musi sam wskazywać pochodzenie odpowiedzi. Wynik skryptu i decyzję końcową zapisujemy osobno. Przerwanego działania o niepewnym skutku nie ponawiamy. Propozycje do kolejnej iteracji to osobny pomiar pełnego wznowienia oraz udokumentowany sposób rozstrzygnięcia niepewnego skutku przez operatora. Żadna z tych propozycji nie zmienia automatycznie limitów ani uprawnień.
