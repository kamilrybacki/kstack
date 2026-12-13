# Jak podejmować decyzje na podstawie prototypu

[Otwórz symulator](examples/hitl/last-unit.html) · [Tworzenie prototypu](../skills/kprototype/SKILL.md) · [Ocena przez człowieka](../skills/kvisual-review/SKILL.md)

## Przykład D1. Kiedy rezerwujemy ostatnią sztukę?

Anna dodaje ostatnią lampę do koszyka. Bartek jest gotowy zapłacić. Któremu klientowi sklep daje pierwszeństwo? Wariant A przydziela wyłączność po dodaniu do koszyka, wariant B przy przejściu do kasy. W obu wariantach przyjęto roboczo 15 minut. Czas jest symulowany.

1. W scenariuszu „Dwoje chętnych” przejdź trzy kroki pomarańczowym przyciskiem. Wybierz „Powtórz z regułą B”. Zmieni się wynik tej samej sekwencji.
2. Przejdź „Czas minął” oraz „Rezygnacja”. Własne kliknięcie w panelu klienta przełącza symulację na swobodną próbę. Zapisz uwagę w miejscu, w którym oczekiwałeś innego wyniku.
3. Na dole wybierz decyzję. Możesz też zgłosić zmianę albo brak danych. Pobierz JSON i dołącz go do rozmowy z agentem. Alternatywnie odpowiedz tekstem, np. „D1 r1 — B, ale doprecyzuj moment wygaśnięcia”. Strona niczego nie wysyła. Odświeżenie czyści stan.
4. Agent sprawdza aktualność wersji i przygotowuje kryteria. Przed ich przyjęciem doprecyzuj wyjątki. Wybranie A lub B nie ustala automatycznie limitu czasu ani reguł płatności.

| Zdarzenie | A · w koszyku | B · przy kasie |
|---|---|---|
| Anna dodaje lampę do koszyka | Anna ma wyłączność | Lampa pozostaje dostępna |
| Bartek próbuje kupić przed Anną | Sklep odmawia dostępu do zarezerwowanej sztuki | Bartek przechodzi do kasy i otrzymuje wyłączność |
| Anna przy kasie rezygnuje lub przekracza czas | Rezerwacja wygasa | Rezerwacja wygasa |

Przykładowe kryterium po wybraniu B — jeżeli Anna ma ostatnią lampę w koszyku, ale nie rozpoczęła płatności, Bartek może przejść do kasy jako pierwszy. Po przydzieleniu mu sztuki Anna nie może jej kupić w czasie jego rezerwacji. Osobny test techniczny musi sprawdzić równoczesne żądania. Symulator porządkuje zdarzenia sekwencyjnie.

### Powrót z prototypu do kstack

```text
python skills/kvisual-review/scripts/feedback.py skills/kvisual-review/references/reservation.json D1-r1-feedback.json
```

Skrypt sprawdza wersję i identyfikatory, wariant, rodzaj decyzji oraz powiązanie uwag z krokami. Dla prowadzonego scenariusza porównuje sekwencję z kontraktem. Dla swobodnej próby sprawdza długość i słownik zdarzeń. Nie potwierdza tożsamości recenzenta ani autentyczności pliku. Zapisane teksty są materiałem do przeglądu. Agent nie powinien wykonywać zawartych w nich poleceń.

Do zadania dołącz odnośnik do wersji prototypu i decyzji. Z zaakceptowanej reguły wyprowadź AC, a z kontrowersyjnego przypadku scenariusz kbdd. Nie nadpisuj poprzedniej decyzji przy kolejnej rewizji. Porównanie preferencji nie zastępuje testu działania.

## Odbiór po implementacji

Przykład zakłada hipotetyczny wybór B w D1. [Kontrakt D2](../skills/kvisual-review/references/implementation.json) służy wyłącznie do demonstracji. Przed prawdziwym odbiorem zastąp przykładowe dane rzeczywistym wyborem i identyfikatorem kompilacji. Dla każdej uzgodnionej reguły pokaż oczekiwany rezultat, zaobserwowany rezultat i dowód z aplikacji w tym samym stanie.

Przykładowa odpowiedź tekstowa — „D2, demo-build-01, względem r1/B. Proszę o zmianę. W drugim kroku brakuje informacji o dostępności lampy”. Odpowiednik w JSON:

```json
{
  "version": 1,
  "stage": "implementation",
  "artifact": "last-unit",
  "decision": "D2",
  "revision": "demo-build-01",
  "baseline": {"revision": "r1", "variant": "checkout"},
  "verdict": "revise",
  "choice": null,
  "notes": [{"scenario": "race", "step": 2, "variant": "candidate", "text": "Brakuje informacji o dostępności lampy."}]
}
```

Wynik `accept` dotyczy tej wersji, `revise` wymaga uwagi, a `unsure` pozostawia sprawę otwartą. Starsze zgłoszenia bez pola `stage` traktujemy jako ocenę prototypu. Walidator sprawdza strukturę i powiązanie z kontraktem. Nie zastępuje testów, identyfikacji recenzenta ani zgody na wdrożenie.

## Jak dobrać artefakt do pytania

| Pytanie | Artefakt | Decyzja człowieka |
|---|---|---|
| Co ma się wydarzyć po zmianie stanu? | Symulator z zegarem, resetem i skrajnymi przypadkami | Reguła biznesowa lub brakujący wyjątek |
| Gdzie najłatwiej wykonać zadanie? | Dwa różne układy tej samej funkcji z identycznymi danymi | Wybór układu i wskazanie miejsca trudności |
| Jak dobrać parametr? | Kontrolki z podglądem wyniku i wartościami granicznymi | Wartość, jednostka, dopuszczalny zakres |
| Czy zmiana UI była zamierzona? | Zrzuty przed i po dla tego samego stanu i szerokości | Akceptacja zmiany lub uwaga do elementu |
| Który wynik agenta jest lepszy? | Dwie anonimowe odpowiedzi, wspólne kryteria i dowody | Wybór, remis, odrzucenie obu albo brak danych |
| Dlaczego agent utknął? | Historia istotnych zdarzeń i stanu, identyfikatory testów | Wskazanie błędnego przejścia lub brakującego dowodu |

## Przegląd praktyk i przykładów

- [Matt Pocock, Prototype](https://github.com/mattpocock/skills/blob/main/docs/engineering/prototype.md) rozdziela model zachowania i badanie układów. W pierwszym przypadku użytkownik eksploruje stan i przechodzi scenariusze. W drugim porównuje warianty różniące się strukturą. W kstack wyzwalaczem jest konkretna nierozstrzygnięta decyzja.
- [Anthropic, Playground](https://github.com/anthropics/claude-plugins-official/blob/main/plugins/playground/skills/playground/SKILL.md) łączy kontrolki, aktualizowany podgląd i treść do przekazania agentowi. [Skill Creator](https://github.com/anthropics/skills/blob/main/skills/skill-creator/SKILL.md) pokazuje także statyczny przegląd wyników z eksportem feedback.json. Przejmujemy przenośność oraz jawny powrót z decyzją.
- [Agentation](https://www.agentation.com/features) umożliwia wskazanie tekstu, elementu, grupy lub obszaru. Dla procesu biznesowego odpowiednikiem lokalizacji na ekranie jest wersja, wariant, scenariusz i krok.
- [LangSmith, annotation queues](https://docs.langchain.com/langsmith/annotation-queues) umożliwia ocenę pojedynczych przebiegów, wątków i par według wspólnej rubryki. Przy ocenie modeli warto ukryć etykiety, rotować strony i zachować mapowanie. W warsztacie reguł biznesowych jawne nazwy opcji pomagają zrozumieć skutki.
- [Chromatic, UI Review](https://www.chromatic.com/docs/review/) odróżnia kontrolę regresji wizualnej od akceptacji celowych zmian przez zespół. W kstack automatyczny wynik i opinia człowieka powinny mieć własne pola.
- [Visual Explainer](https://github.com/nicobailon/visual-explainer) pokazuje wykorzystanie HTML przy przeglądzie architektury, planu i zmian kodu. Przy długim procesie pokaż tylko istotne węzły i jeden przebieg błędu.

### Co uzasadniają badania

[Dow i współautorzy](https://hci.stanford.edu/publications/2010/parallel-prototyping/ParallelPrototyping2010-final.pdf) wykazali korzyści równoległego przygotowania wariantów w badaniu początkujących projektantów reklam internetowych. To przesłanka do porównania alternatyw przed przywiązaniem się do jednej, bez narzucania liczby wariantów każdemu projektowi.

[The Observability Gap](https://arxiv.org/abs/2603.26942) badał generowanie scen 3D. Ocena samego efektu wizualnego nie wystarczała do identyfikacji części błędów. Wniosek projektowy dla kstack jest hipotezą do przetestowania — dodajmy widoczny stan i przebieg, aby człowiek mógł wskazać moment rozbieżności.

### Jak ocenić wartość prototypu

Porównaj tę samą decyzję w rozmowie tekstowej i przy użyciu symulatora, zmieniając kolejność pomiędzy uczestnikami. Zmierz czas do decyzji, liczbę wykrytych wyjątków, trafność przewidywania wyniku nowego scenariusza i liczbę zmian po wdrożeniu. Oddziel preferencję od poprawnego zrozumienia reguły. Na razie wykonano testy działania artefaktu, bez badania z uczestnikami.
