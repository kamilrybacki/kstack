# Runtime kstack · plan MVP

Epik Beads `task-iun`, etykieta `kstack-runtime`. Stan i przydziały prac są w Beads. Ten dokument opisuje zakres techniczny i kryteria odbioru.

## Pierwszy działający przebieg

Osoba rozwijająca kstack chce sprawdzić lokalną zmianę, przerwać pracę i wrócić do niej bez powtarzania zaakceptowanych kroków. Wybiera lokalny pakiet kverify. CLI pokazuje plan, kontroluje zgodność wersji, uruchamia zaufane skrypty i przekazuje żądania do istniejącego harnessu. Wynik zawiera werdykt, wymagane dowody i pozostały budżet napraw.

Poza MVP pozostają zdalne pobieranie pakietów, własny klient modeli, automatyczna publikacja i wykonywanie niezaufanego kodu. Lokalne scenariusze wykorzystują kontrolowane odpowiedzi harnessu. Symulacja recenzji nie stanowi rzeczywistej recenzji wydania.

## Kolejność prac

| ID | Zadanie | Zależy od | Sprawdzenie |
|---|---|---|---|
| [MVP-1](#kontrakty-v1) · task-dya | Kontrakty v1 i przykłady | — | Poprawny przykład przechodzi, wadliwa wersja lub limit odpada |
| MVP-2 · task-ctv | Monorepo Python + uv, CLI i lokalny pakiet | 1 | Plan bez skutków ubocznych, wykrycie zmiany zawartości |
| MVP-3 · task-58k | Stan i wznowienie | 1 | Restart zachowuje limit, konkurencyjne wznowienia nie powielają akcji |
| MVP-4 · task-tl0 | Kroki tool, agent, human | 3 | Odpowiedź o niewłaściwej rewizji, kroku lub etapie zostaje odrzucona |
| MVP-5 · task-60w | Krok script, kverify i kperf | 2, 3 | PASS, FAIL i UNKNOWN trafiają do właściwych gałęzi bramki |
| MVP-6 · task-k3d | Pilotaż na zmianie w kstack | 4, 5 | Sukces, blokada, wznowienie i odtworzenie dowodów bez operacji produkcyjnych |

Po MVP-1 można niezależnie rozwijać ładowanie pakietów i stan wykonania. Gotowe skrypty pod skills/ pozostają użyteczne bez CLI.

## Kontrakty v1

Przed kodem wykonawczym przygotuj w schemas/ wersjonowane JSON Schema. Każdy kontrakt powinien mieć poprawną i niepoprawną próbkę. Uwzględnij obecny format plików lub opisz jawną migrację.

| Schemat | Zakres |
|---|---|
| skill-manifest | Nazwa, wersja, zależności, ścieżki, skróty i rozmiary |
| blueprint | Uporządkowane kroki, warunki, wejścia i limity |
| kstack-lock | Wybrany provider, wersja i digest |
| evaluation | Przypadki, metryki, kryteria i ustalone budżety wydajności |
| verification-report | Baza, rewizja, dowody, wyniki kontroli i recenzji |
| capsule | Zanonimizowane zdarzenia, środowisko i wynik do odtworzenia |

Stan wykonania musi dodatkowo zachować identyfikatory przebiegu, kroku i wersji, liczbę napraw oraz informacje o oczekującej odpowiedzi. Samo odtworzenie zapisu nie wywołuje narzędzi.

## Odbiór na własnym projekcie

1. kplan definiuje przed zmianą kryteria i syntetyczne dane. kbdd opisuje ścieżkę pozytywną oraz odpowiedź z poprzedniej rewizji.
2. kverify sprawdza poprawność zmiany. Dla istotnych kosztów mierzymy czas wczytania lokalnego pakietu i narzut wznowienia dla stałej liczby plików oraz zdarzeń. Oddzielamy zimny start od kolejnych uruchomień. Najpierw zbieramy bazę. Próg wymaga uzasadnienia przed porównaniem.
3. kperf porównuje zgodne serie. Brak danych wymaganych przez kontrakt pozostawia zadanie otwarte. kbenchmark porównuje skuteczność wersji bez mieszania prób rzeczywistych z replay.
4. kreplay sprawdza integralność kapsuły. kretro zapisuje obserwacje i proponuje poprawki. Przy wysokim ryzyku rzeczywista ocena innego dostawcy nadal jest wymagana.
