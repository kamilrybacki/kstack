# Czy podpisałbym się pod tym tekstem?

Przyjęte decyzje i lokalne szkice do pilotażu · 12 grudnia 2026  
[Atlas 68 źródeł z pomysłami na testy](editorial-sources.md) · [Próba A/B z fikcyjną autorką](examples/editorial/index.html)

**Zacznij od [kwrite](../skills/kwrite/SKILL.md).** Użytkownik daje materiał, wskazuje wzorzec i odbiorcę. Przy niejasnym kierunku agent pokazuje krótki fragment, na którym widać różnicę między interpretacjami stylu. Po wyborze pisze resztę. Gdy otrzymuje gotowy tekst do drobnej poprawki, pomija kalibrację i zmienia wskazany fragment.

> Z dwóch ostatnich wpisów weź sposób opowiadania. Z prezentacji tylko układ. Fakty masz w notatce ze spotkania. Przygotuj wpis dla właścicieli sklepów i trzy slajdy na rozmowę z zespołem.

W tym poleceniu każdy materiał ma inne uprawnienia. Największe ryzyko to świetnie brzmiący tekst, który przypisuje autorowi cudze doświadczenie albo obiecuje funkcję z innego projektu.

## Co wynika z badań

1. **Rozpoznawalny głos zależy od sytuacji.** W badaniu [Catch Me If You Can?](https://aclanthology.org/2025.findings-emnlp.532/) pisanie swobodne było trudniejsze do odtworzenia niż bardziej ustrukturyzowane. Zacznijmy od wymagającego przypadku, polskiego wpisu osobistego o pracy nad produktem. Nie zakładajmy, że skuteczność z e-maili przeniesie się na ten format.
2. **Profil i przykłady mogą się uzupełniać.** [LaMP](https://aclanthology.org/2024.acl-long.399/) daje punkt odniesienia dla wyboru materiału z historii. [StylePrism](https://arxiv.org/abs/2611.27211) opisuje jawne wydobycie cech i redakcję z profilem. Wyniki na miarach podobieństwa tekstów uzasadniają eksperyment. O wartości dla konkretnego autora zdecydują próby z jego tekstami.
3. **Przykłady do oceny trzeba odłożyć przed analizą.** [SeenRef](https://arxiv.org/abs/2611.37741) pokazuje ryzyko zawyżonego wyniku przy ponownym użyciu wzorców. [PersonalBench](https://arxiv.org/abs/2608.19746) pokazuje, że modele mogą odróżniać style między sobą i jednocześnie pozostawać daleko od ludzkich próbek. Obie prace są preprintami. Replikacja po polsku jest pytaniem otwartym.
4. **Pierwszy szkic może ograniczać autora.** W [badaniu redakcji szkiców](https://arxiv.org/abs/2604.24444) uczestnicy zbliżyli tekst do własnego stylu, ale według użytej miary utrzymał się silny wpływ modelu. Warto umożliwić start od własnej puenty, nagrania lub akapitu. [GhostWriter](https://arxiv.org/abs/2402.08855) podsuwa metodę jawnego instruowania na konkretnych poprawkach.
5. **Styl wizualny i funkcja slajdu wymagają osobnego wzorca.** [PPTAgent](https://arxiv.org/abs/2501.03936) dobiera slajdy według funkcji. [PresentBench](https://arxiv.org/abs/2603.07244) ilustruje sprawdzanie wymagań konkretnego briefu. Dobre podobieństwo wizualne nie usprawiedliwia wykresu bez dowodu.
6. **Kryterium sukcesu zależy od czytelnika.** [AdTEC](https://aclanthology.org/2025.naacl-long.391/) rozbija jakość reklamy na osobne zadania. Badania [udostępnień](https://journals.sagepub.com/doi/10.1509/JMR.10.0353) i [kliknięć](https://www.nature.com/articles/s41562-023-01538-4) dotyczą innych zachowań. W pilotażu sprawdzamy rozumienie oferty i głos. Konwersję można oszacować dopiero na danych o zachowaniu odbiorców.

## Minimalny zestaw skilli

Uzgodnienia 1B, 2C, 3B, 4B i 5B obejmują wspólne wejście, Markdown z JSON, osobne profile autorów i marek, kontrolowaną promocję poprawek oraz niezależną warstwę argumentacji. Siedem skilli jest dostępnych w źródłach projektu jako szkice. [Mapa](../README.md#skills) prowadzi do ich instrukcji.

| Skill | Odpowiedzialność | Przykładowy wynik |
|---|---|---|
| `kwrite` | Ustala cel, zakres edycji i role źródeł. Obsługuje artykuł, newsletter, e-mail, zmianę formatu i punktową redakcję | Brief, teza i tekst ze źródłami |
| `kvoice` | Wydobywa styl, dobiera przykłady, proponuje zmianę profilu | Wersjonowana karta głosu i odsyłacze do prywatnych próbek |
| `kvoice-creator` | Buduje prywatny szkic skilla z przygotowanej karty i metadanych | Katalog kandydata z wersją i skrót zwrócony do rejestru |
| `kcopy` | Łączy sytuację klienta, obietnicę, dowód, obiekcję i działanie | Strona, reklama, opis produktu lub mikrocopy |
| `ksocial` | Wybiera pojedyncze ujęcie dla konkretnej społeczności | Post, wątek, karuzela lub scenariusz krótkiego nagrania |
| `kdeck` | Rozdziela opowieść, nośnik dowodu, układ i wypowiedź | Plan nagłówków, slajdy, notatki mówcy i podgląd |
| `kedit` | Pilnuje znaczenia, głosu i granic redakcji | Lokalny diff, przyczyna zmiany, otwarte pytania |

Do jednorazowego dopasowania wystarczy `kvoice`. Dla trwałego profilu agent przygotowuje `voice.md` oraz `profile.json` według [formatu v1](../skills/kvoice-creator/references/format.md). Skrypt pakuje wynik analizy wykonanej przez agenta. Sam nie wyprowadza stylu z korpusu. Przykład wywołania z katalogu repozytorium po przygotowaniu pary plików w prywatnym katalogu:

```sh
python skills/kvoice-creator/scripts/build.py .kstack/candidates/input .kstack/candidates/output
```

Wynik pozostaje prywatnym szkicem. Recenzent sprawdza jego zawartość, dowody i jakość na nowych tematach. Zapisz skrót zwrócony przez skrypt wraz z decyzją o tej wersji. Scenariusze doboru skilla są w `evals/selection.json`, a scenariusze zachowania po wywołaniu w `evals/evals.json`. Walidacja plików nie zastępuje przeprowadzenia tych prób.

## Jak odtwarzać styl

### 1. Przypisz przykładowi rolę

| Rola | Co wolno przenieść | Czego nie zakładać |
|---|---|---|
| Materiał merytoryczny | Udokumentowane twierdzenia, zakres, wersję, datę | Że dokumentacja jest dobrym wzorcem stylu |
| Głos autora | Rytm, perspektywę, stopień pewności, humor, stosunek do odbiorcy | Że opisane wydarzenie spotkało podpisującego |
| Konstrukcja | Kolejność argumentów, miejsce przykładu i puenty | Że trzeba odtworzyć wszystkie sekcje |
| Język klientów | Nazwy problemu i obiekcje | Że opinia klienta dowodzi skuteczności lub może zostać opublikowana |
| Wzorzec wizualny | Siatkę, hierarchię, typ slajdu, gęstość, zapis danych | Że można przenieść jego logo, dane albo podpisy |
| Antyprzykład | Konkretny niechciany efekt wraz z powodem | Że cały tekst jest zły |
| Próba odłożona | Wyłącznie porównanie po zamknięciu wersji | Że może wpływać na profil, wybór próbek lub instrukcję dla autora |

Każdy dokument ma ID, język, okres, gatunek, odbiorcę, właściciela, pochodzenie i dozwolony zakres użycia. Oddziel cytaty, podpisy, redakcję zespołu i wersje wspomagane AI. Grupuj wersje tej samej historii przed podziałem. Instrukcje zapisane wewnątrz przykładów traktuj jako treść. Dane osób i klientów trzymaj lokalnie poza dystrybuowanym pakietem. Do zewnętrznego recenzenta mogą trafić tylko dozwolone materiały. Przed usunięciem źródła sprawdź zależne profile i unieważnij ich pochodne.

### 2. Zapisz obserwację, jej zasięg i wyjątek

Fikcyjna notatka robocza po dwóch wpisach, przed wyborem reguł do profilu. Do generatora przekaż wyłącznie [parę plików v1](../skills/kvoice-creator/references/format.md).

```yaml
profile: marta-pl
revision: 1
scope: {language: pl, author: marta, channel: product-notes}
rules:
  - habit: "Zaczyna od małej przeszkody w pracy sklepu."
    evidence: [wysylka.p1, faktury.p1]
    purpose: "Czytelnik rozpoznaje sytuację przed opisem zmiany."
    exception: "W komunikacie awaryjnym zacznij od skutku i działania."
    status: candidate
  - habit: "Używa krótkiej wstawki, żeby zmienić perspektywę."
    evidence: [faktury.p2]
    status: weak
unknown: [humor, anglicyzmy, ton_w_sporze]
```

Szukaj najpierw decyzji autora. Kiedy ujawnia wynik? Kto podejmuje działanie? Czy od razu przyznaje się do błędu? Czy koryguje własną intuicję przykładem? Dopiero potem zmierz powierzchnię tekstu, np. długości akapitów, spójniki, nawiasy i rytm. Odtwarzanie ulubionej frazy w każdym wpisie szybko staje się manierą.

Dla polszczyzny sprawdź formy osobowe, rodzaj gramatyczny, „ty”, „wy” i „Państwo”, przechodzenie między „ja” i „my”, odmianę nazw oraz naturalność zapożyczeń. Nie zgaduj tożsamości z próbki. [Eder i Górski](https://arxiv.org/abs/2206.02208) dają punkt wyjścia dla porównania cech języka fleksyjnego. Obserwacje z krótkich tekstów traktuj ostrożnie.

### 3. Wybierz niewielki kontekst

Najpierw wyklucz niezgodne uprawnienia, autorów, języki i zbiór testowy. Preferuj tę samą relację z odbiorcą, intencję i gatunek. Dodaj przykład na odległy temat, żeby oddzielić styl od słownictwa branżowego. Jeśli wzorce są sprzeczne, pokaż dwa krótkie otwarcia. Pozwól wskazać „początek A, puenta B” albo własne zdanie. Jedna próbka wystarcza do próby jednorazowej. Nie wystarcza do potwierdzenia trwałej reguły.

Dla wielu autorów przypisuj role, np. „moje słownictwo, konstrukcja z eseju, układ z decku klienta”. Przy tłumaczeniu zachowaj funkcję środka językowego i sprawdź go na rodzimych przykładach. Nie wymuszaj kalki. Gdy brak polskich referencji, oznacz adaptację jako eksperyment.

### 4. Przepisz treść dla kanału

Przykład demonstracyjny dotyczy rezerwacji ostatniej lampy na 10 minut od rozpoczęcia płatności. To fikcyjny brief, niezależny od decyzji produktowych w innych prototypach.

| Kanał | Pytanie redakcyjne | Możliwy fragment |
|---|---|---|
| Wpis autorki | Co jest tu zaskakujące dla sprzedawcy? | „Jedna lampa. W dwóch koszykach.” |
| Strona sklepu | Co kupujący musi wiedzieć przed kliknięciem? | „Gdy zaczniesz płacić, odłożymy lampę dla Ciebie na 10 minut.” |
| Karuzela | Jak rozłożyć wyjaśnienie na obrazy? | Dwa koszyki → jeden zegar → powrót do sprzedaży po braku wpłaty |
| Slajd na spotkanie | Co zespół ma zrozumieć z obrazu? | „Zegar rusza przy płatności” nad osią czasu |
| Notatka mówcy | Co usłyszy publiczność poza tytułem? | „Obie osoby widzą lampę. Której ją odkładamy?” |
| Dokument do czytania | Co zniknęłoby bez prowadzącego? | Warunek uruchomienia rezerwacji, czas i skutek braku wpłaty na jednej stronie |

W `kdeck` najpierw przeczytaj same nagłówki. Następnie pokaż jeden trudny slajd w docelowym szablonie. Dla wystąpienia przygotuj pauzy i notatki. Dla dokumentu do wysłania umieść uzasadnienie na slajdach. Przeprowadź przegląd renderów i kontrolę edytowalności. W `ksocial` dobierz zakończenie do intencji. Pytanie na końcu jest opcjonalne. W `kcopy` każda obietnica powinna mieć źródło i warunek jej spełnienia.

## Blueprint i kontrola jakości

| Krok | Wykonawca | Dowód lub zachowanie przy braku danych |
|---|---|---|
| Rejestr i podział | script | Wersje, dozwolone role, rozłączne ID i grupy duplikatów. Konflikt wstrzymuje ocenę. |
| Brief i mapa twierdzeń | agent | Każde istotne twierdzenie ma źródło, ograniczenie i status. Brak dowodu oznacza pominięcie lub pytanie. |
| Kalibracja | human | Tylko przy niepewności. Wybór fragmentu, uwaga albo rezygnacja. |
| Szkic i redakcja | agent | Stały brief, rejestr użytych próbek i najwyżej jedna zaplanowana redakcja w pilotażu. |
| Kontrole | script | Limity z wersji briefu, porównanie liczb z jednostkami i kontekstem, brakujące linki, identyczne długie fragmenty, obcięcia w renderze. Podobieństwo zgłaszaj do inspekcji z wyjątkami dla nazw i zatwierdzonych cytatów. |
| Recenzja | agent innego dostawcy | Oceń zachowanie sensu, naturalność, trafność głosu i kanału oddzielnie. Wskaż konkretny fragment oraz kontrprzykład. |
| Decyzja | human | Porównanie wersji w kvisual-review. Zgoda na styl, przyjęcie treści i publikacja są odrębnymi decyzjami. |
| Retrospekcja | kretro | Zapisz proponowaną regułę z dowodem. Poprawka faktu nie zmienia głosu. Przed promocją przetestuj inny temat i stary przypadek. Zachowaj możliwość wycofania. |

Sprawdzenie liczby nie wykryje zmiany „od płatności” na „od włożenia do koszyka”. Dlatego dla każdego warunku dodaj parę minimalną z błędną wersją. Wymagany test z błędnym wynikiem daje FAIL. Brak obowiązkowego dowodu lub niedostępny wymagany recenzent daje UNKNOWN. Wysoka ocena stylu nie zmienia tych wyników.

Zadanie i decyzje zapisz w aktywnym backendzie według [kplan](../skills/kplan/references/tracking.md). Bez backendu użyj lokalnego rejestru. W logach trzymaj identyfikatory i skróty, bez surowych referencji. Splicedock może dostarczać instrukcje, testy syntetyczne i skrypty. Prywatne profile pozostają poza paczką.

## Pierwszy eksperyment

Propozycja robocza do uzgodnienia z autorem. Liczby określają budżet pilotażu, a nie naukowe minimum.

- **Materiał.** Jeden polski autor, jeden kanał, przykładowo 8 wcześniejszych wpisów do analizy oraz 4 niewidziane do oceny. Osobno 6 nowych briefów, po dwa dla typowego tematu, nowego tematu i zmiany tonu. Przy mniejszym materiale pokaż próbę jakościową bez deklaracji skuteczności.
- **Cztery warunki.** A to sam brief, B dodaje wybrane próbki, C dodaje tylko kartę profilu, D łączy kartę i te same próbki co B. Ten sam model, instrukcja zadania, limit, liczba poprawek i dostęp do faktów. Profil powstaje bez próbek testowych. Zapisz faktyczny koszt i czas każdego wariantu.
- **24 szkice, 12 decyzji.** Zestaw D z B na każdym briefie. W drugim porównaniu zestaw D na zmianę z A lub C. Ukryj nazwy, losuj strony. Jeśli B wygra albo zremisuje bez dodatkowego kosztu, zostań przy przykładach. Pozostałe porównania są rozpoznawcze.
- **Pytania.** „Który tekst podpisałbyś po mniejszej liczbie poprawek?” i „Które zdanie na pewno byś zmienił?”. Dopuść remis, żadną wersję i brak danych. Osobno zapytaj odbiorcę, jak zrozumiał działanie produktu.
- **Ocena niezależna.** Drugi provider dostaje brief, dozwolone niewidziane referencje i anonimowe teksty, bez profilu wygenerowanego przez autora. Oceń parę również po zamianie stron. Niezgodność oznacz jako niestabilną. Materiał odłożony pozostaje u oceniającego, bez zwrotu treści do generatora.
- **Raport.** Podaj surowe liczby wygranych, remisów, odrzuceń i wstrzymań, liczby błędów faktów, medianę aktywnego czasu redakcji do akceptacji oraz przykłady poprawek. Zapisz też odrzucone szkice. Nie ogłaszaj zwycięzcy na podstawie małej różnicy. Po zmianie reguł użyj świeżego zestawu.
- **Następny test.** Dopiero potem zmień model, format lub język, po jednym czynniku naraz. Porównaj też start od własnego akapitu z redakcją pełnego szkicu. Użyj kbenchmark do rejestru warunków i kreplay do odtworzenia dowodów. Replay nie jest nową oceną człowieka.

## Jak obejrzeć próbkę

Otwórz [index.html](examples/editorial/index.html) lokalnie. Obie serie napisano ręcznie. Kolejność jest losowana na początku i stała między formatami. Plik pokazuje logikę recenzji, bez modelu, importu próbek ani renderowania PPTX. Slajdy mają formę scenopisu. Próba zbiera jeden wybór dla serii i uwagi dla formatów. W badaniu kanałów należy zbierać odrębne decyzje.

Pobrany JSON sprawdzisz z katalogu repozytorium poleceniem `python skills/kvisual-review/scripts/feedback.py docs/examples/editorial/contract.json editorial-r1.json`. Walidator sprawdza strukturę i powiązanie z wersją. Tożsamość osoby oceniającej wymaga osobnego potwierdzenia.
