# Atlas źródeł · warsztat redakcyjny kstack

Przegląd z 12 grudnia 2026 r. [Projekt i plan pilotażu](editorial.md) · [Próbka interaktywna](examples/editorial/index.html)

To celowy przegląd porównawczy. Szukałem po angielsku i polsku przez Exa i wyszukiwarkę internetową, m.in. pod hasłami *writing voice samples SKILL.md*, *personalized style imitation*, *post-editing personal style*, *authorship verification Polish*, *ad text generation evaluation*, *reference slide generation*, *assertion evidence*. Pierwszeństwo miały instrukcje, strony autorów, artykuły źródłowe i materiały z rozpoznawalnym mechanizmem do sprawdzenia. Uwzględniam też wyniki podważające przydatność personalizacji.

Opisy skilli mówią, co zalecają ich autorzy. Nie mierzyłem ich skuteczności ani popularności. Dla publikacji korzystałem z dostępnych abstraktów, wyników i materiałów autorów. Przy książkach podaję publiczny punkt dostępu, czasem tylko opis wydawcy lub materiały dodatkowe. Nie zakładam, że wszystkie pełne teksty są darmowe. Ostatnia kolumna to moja propozycja zastosowania w kstack. Linki do repozytoriów wskazują ruchomą gałąź. Przed zapożyczeniem kodu trzeba ustalić rewizję i warunki licencji.

## Głos autora i marki

| Materiał | Co wnosi | Jak sprawdzić w kstack |
|---|---|---|
| [Personal Voice Capture](https://github.com/eranshir/personal-voice-capture/blob/main/skills/personal-voice-capture/SKILL.md) | Próbki i poprawki autora zamienia w instrukcje, reguły kontekstowe i testy. | Wyprowadź z korekty hipotezę. Pokaż ją w drugim, nowym tekście. |
| [Voice Profile Builder](https://github.com/paultaki/voice-profile-builder/blob/main/README.md) | Preferuje teksty sprzed używania asystentów. | Pytaj o rzeczywiste autorstwo. Data sama go nie dowodzi. |
| [Mimic](https://github.com/xatuke/mimic/blob/main/README.md) | Buduje przenośny skill i próbuje go na neutralnych tematach. | Przenieś rytm na nową branżę bez nazw z oryginału. |
| [Write Like Me](https://github.com/vinta/hal-9000/blob/main/skills/write-like-me/SKILL.md) | Przykład konkretnego głosu w różnych gatunkach pisania technicznego. | Sprawdź, co znika między opisem PR a wpisem na blogu. |
| [Ghostwriter](https://github.com/joshferrara/ghostwriter/blob/main/SKILL.md) | Rozdziela budowę i stosowanie poradnika autora. | Zwykły draft nie ma prawa nadpisywać profilu. |
| [Voice Skill Generator](https://github.com/RheingoldAI/voice-skill-generator/blob/main/README.md) | Pakuje wydobyty styl do powtarzalnej instrukcji. | Sprawdź przenośność profilu między harnessami. |
| [Voice DNA](https://github.com/kzarzycki/agent-skills/blob/main/content/skills/voice-dna/SKILL.md) | Analiza w ośmiu wymiarach i wskazywanie fragmentów. | Zachowaj dowody. Zrezygnuj z procentów bez kalibracji. |
| [Brand Voice · Discover Brand](https://github.com/anthropics/knowledge-work-plugins/blob/main/partner-built/brand-voice/skills/discover-brand/SKILL.md) | Oddzielny etap znajdowania materiałów do analizy. | Dopuszczaj wyłącznie wskazane źródła, pokaż listę odrzuconych. |
| [Brand Voice · Guideline Generation](https://github.com/anthropics/knowledge-work-plugins/blob/main/partner-built/brand-voice/skills/guideline-generation/SKILL.md) | Tworzy wytyczne i opisuje zmianę tonu zależną od sytuacji. | Porównaj ogłoszenie i przeprosiny tej samej marki. |
| [Brand Voice · Enforcement](https://github.com/anthropics/knowledge-work-plugins/blob/main/partner-built/brand-voice/skills/brand-voice-enforcement/SKILL.md) | Stosuje istniejące zasady przy tworzeniu materiałów. | Przetestuj konflikt między regułą marki i prywatnym stylem autora. |
| [Jasper Brand Voice · produkt](https://help.jasper.ai/hc/en-us/articles/18618693085339-Brand-Voice) | Analizuje dostarczone teksty i pozwala używać domyślnego głosu. | Pokazuj, który profil jest aktywny. Nie przenoś go między klientami. |

## Copy, posty i ponowne wykorzystanie materiału

| Materiał | Co wnosi | Jak sprawdzić w kstack |
|---|---|---|
| [Marketing Skills · copywriting](https://github.com/coreyhaines31/marketingskills/blob/main/skills/copywriting/SKILL.md) | Rozpoznaje zakres pracy i wymaga poparcia obietnic. | Podaj materiał z niepotwierdzonym „dwa razy szybciej”. Oczekuj usunięcia liczby albo pytania o dowód. |
| [Marketing Skills · social](https://github.com/coreyhaines31/marketingskills/blob/main/skills/social/SKILL.md) | Uwzględnia format, konto i relację z budowy produktu. | Z jednego changelogu napisz wpis twórcy i wpis marki. |
| [Marketing Skills · copy-editing](https://github.com/coreyhaines31/marketingskills/blob/main/skills/copy-editing/SKILL.md) | Rozróżnia redakcję i pisanie od zera. | Zablokuj zmiany poza wskazanym akapitem. |
| [Anthropic · content-creation](https://github.com/anthropics/knowledge-work-plugins/blob/main/marketing/skills/content-creation/SKILL.md) | Instrukcje dla różnych kanałów, m.in. newslettera i strony. | Użyj jako bazy porównawczej bez personalizacji. |
| [Humanizer](https://github.com/blader/humanizer/blob/main/SKILL.md) | Katalog charakterystycznych konstrukcji do redakcji. | Sprawdź, czy redaktor uszanował autorskie powtórzenie. Lista jest wskazówką. |
| [Post Writer](https://github.com/charlie947/social-media-skills/blob/main/skills/post-writer/SKILL.md) | Korzysta z zatwierdzonych przykładów konkretnego autora. | Zablokuj pobieranie podobnego tematycznie posta współpracownika. |
| [Writing Style and Tone](https://github.com/social-media-skills/skills/blob/main/skills/writing-style-and-tone/SKILL.md) | Oddziela ton od reguł danego formatu i perswazji. | Zmień format przy zachowaniu tego samego stanowiska. |
| [Repurpose](https://github.com/agentreacher/skills/blob/main/skills/repurpose/SKILL.md) | Rozkłada źródło na idee, dowody, obiekcje i możliwości wizualne. | Wygeneruj różne ujęcia, sprawdź wspólne liczby i zastrzeżenia. |

## Prezentacje i styl wizualny

| Materiał | Co wnosi | Jak sprawdzić w kstack |
|---|---|---|
| [Anthropic · PPTX](https://github.com/anthropics/skills/blob/main/skills/pptx/SKILL.md) | Praca z istniejącym plikiem i jego kontrola wizualna. | Otwórz wynik po eksporcie, sprawdź tekst i rendering. |
| [Frontend Slides](https://github.com/zarazhangrui/frontend-slides/blob/main/SKILL.md) | Wybór kierunku przez oglądanie próbek HTML. | Pokaż dwa wykonania jednego trudnego slajdu. |
| [Decks](https://github.com/TheMattHub/decks/blob/main/README.md) | Skrypty kontrolują m.in. liczby, rozmiar i czas, potem następuje świeże czytanie. | Wprowadź jedną złą liczbę i przepełnienie w notatkach lub slajdzie. |
| [deck.md](https://github.com/rodrigolourencofarinha/deck.md/blob/main/README.md) | Brief z narracją, tytułami, danymi i źródłami przed projektowaniem. | Zaakceptuj historię czytaną po samych nagłówkach. |
| [Slidewell](https://github.com/bmc-marshall/slidewell/blob/main/README.md) | Uzgadnia nagłówki, buduje edytowalną prezentację w szablonie. | Sprawdź, czy odbiorca zmieni wartość wykresu bez przebudowy grafiki. |
| [Brand Guidelines](https://github.com/anthropics/skills/blob/main/skills/brand-guidelines/SKILL.md) | Przykład jawnych reguł typografii i barw konkretnej firmy. | Zbuduj osobną kartę reguł wizualnych dla marki użytkownika. |

## Badania nad personalizacją i oceną

| Materiał | Co wnosi | Jak sprawdzić w kstack |
|---|---|---|
| [LaMP · ACL 2024](https://aclanthology.org/2024.acl-long.399/) | Zadania personalizacji i dobór danych z historii użytkownika. | Porównaj wybór według tematu z doborem według kontekstu i rodzaju wypowiedzi. |
| [TinyStyler · Findings EMNLP 2024](https://aclanthology.org/2024.findings-emnlp.781/) | Transfer stylu z reprezentacją autorstwa w niewielkim modelu. | Rozważ osobny model dopiero po ocenie prostszych metod na polszczyźnie. |
| [Catch Me If You Can? · Findings EMNLP 2025](https://aclanthology.org/2025.findings-emnlp.532/) | Ponad 400 autorów. Odwzorowanie swobodnego pisania na forach i blogach okazało się trudniejsze niż w bardziej ustrukturyzowanych gatunkach. | Raportuj jakość oddzielnie dla gatunków. |
| [Evaluating Style-Personalized Text Generation · EMNLP 2026](https://aclanthology.org/2026.emnlp-main.168/) | W zadaniach autorów zespoły różnych miar przewyższały pojedyncze miary. | Zestaw werdykt człowieka, ocenę recenzenta i rozkład cech tekstu. |
| [Evaluating Style Transfer for Text · NAACL 2019](https://aclanthology.org/N19-1049/) | Oddziela intensywność transferu, zachowanie treści i naturalność. Badanie dotyczyło zmiany sentymentu. | Wykorzystaj rozdzielenie osi. Sprawdź osobno autorstwo. |
| [Eder i Górski · Stylistic Fingerprints](https://arxiv.org/abs/2206.02208) | Polskie formy fleksyjne, lematy i sekwencje części mowy w rozpoznawaniu autorstwa. | Zestaw znaki, wyrazy i lematy. Nie przenoś wyniku z literatury na pojedynczy post. |
| [StylePrism i SP-Refine · preprint 2026](https://arxiv.org/abs/2611.27211) | 28 cech w 7 grupach, dowody i dwie redakcje. Poprawa ROUGE i METEOR nie rozstrzyga głosu. | Porównaj profil z samymi przykładami przy tym samym budżecie. |
| [SeenRef · preprint 2026](https://arxiv.org/abs/2611.37741) | W części eksperymentów na angielskim i koreańskim użycie tych samych wzorców do oceny zawyżało podobieństwo. | Zostaw osobne teksty testowe i usuń bliskie duplikaty przed podziałem. |
| [PersonalBench · preprint 2026](https://arxiv.org/abs/2608.19746) | W badaniu dwóch rodzin modeli rozpoznawalność różnic między generacjami nie gwarantowała bliskości do autora. | Dodaj autentyczne teksty jako kontrolę oraz teksty innych autorów na ten sam temat. |
| [Fantastic Metrics · preprint 2026](https://arxiv.org/abs/2610.19166) | Wielojęzyczna kalibracja miar względem ocen ludzi. W części ustawień proste miary dorównują sędziom LLM. | Kalibruj osobno dla języka i kanału. Zachowaj prostą bazę. |
| [Judging LLM-as-a-Judge · MT-Bench](https://arxiv.org/abs/2306.05685) | Ryzyko preferowania pozycji, długości i własnego modelu. | Zamień strony i ukryj providerów. Rozbieżność zachowaj w raporcie. |

## Współpraca z autorem

| Materiał | Co wnosi | Jak sprawdzić w kstack |
|---|---|---|
| [CoAuthor · Stanford](https://coauthor.stanford.edu/) | Zbiór sesji współpisania umożliwia analizę procesu. | Zapisuj zaakceptowane zmiany i ich zakres zamiast wyciągać wnioski tylko z finału. |
| [Wordcraft · perspektywa 13 pisarzy](https://arxiv.org/abs/2211.05030) | W eksperymencie z prozą zawodowi twórcy napotkali kłopoty z głosem i rozumieniem treści. | Daj autorowi możliwość napisania początku i zablokowania go przed redakcją. |
| [GhostWriter · badanie interakcji](https://arxiv.org/abs/2402.08855) | Łączy obserwowanie pisania z jawnym uczeniem za pomocą adnotacji. | Dodaj opcję „tylko tutaj” obok „zapamiętaj dla tego kanału”. |
| [Can You Make It Sound Like You? · preprint 2026](https://arxiv.org/abs/2604.24444) | W badaniu 81 osób redakcja zbliżała tekst do autora, choć według użytej miary pozostawał bliżej modelu. Odczucie autorów bywało inne. | Porównaj redakcję gotowego draftu ze startem od trzech własnych zdań. |
| [Doshi i Hauser · Science Advances 2024](https://pubmed.ncbi.nlm.nih.gov/38996021/) | W eksperymencie z opowiadaniami dostęp do sugestii AI podnosił indywidualne oceny, a teksty stawały się bardziej podobne do siebie. | Mierz powtarzalność serii publikacji. Nie uogólniaj efektu na każdy kanał. |

## Badania nad treścią i prezentacjami

| Materiał | Co wnosi | Jak sprawdzić w kstack |
|---|---|---|
| [CAMERA · ACL 2024](https://aclanthology.org/2024.acl-long.54/) | Zbiór do generowania reklam z materiałów źródłowych i porównanie metod oceny z ludźmi. | Przygotuj brief i zatwierdzone materiały do każdej próby. |
| [AdTEC · NAACL 2025](https://aclanthology.org/2025.naacl-long.391/) | Pięć zadań jakości reklam w japońskich realiach operacyjnych. | Oceniaj oddzielnie zgodność z ofertą, język i użyteczność. Sprawdź kryteria na polskich przykładach. |
| [How Concrete Language Shapes Customer Satisfaction · JCR](https://academic.oup.com/jcr/article/47/5/787/5873524) | Konkret w komunikacji z obsługą klienta może wzmacniać poczucie bycia wysłuchanym. | Przetestuj opis konkretnej czynności przeciw abstrakcyjnej korzyści. Nie zakładaj poprawy konwersji. |
| [Berger i Milkman · What Makes Online Content Viral?](https://journals.sagepub.com/doi/10.1509/JMR.10.0353) | Praca łączy pobudzenie emocjonalne z udostępnieniami. | Pytaj o powód przekazania materiału dalej. Nie zakładaj, że udostępnienie oznacza zakup. |
| [Negativity drives online news consumption · Nature Human Behaviour](https://www.nature.com/articles/s41562-023-01538-4.pdf) | Wpływ negatywnych słów na klikalność w badanych nagłówkach informacyjnych. | Sprawdzaj, czy obietnica nagłówka znajduje pokrycie. Kliknięcie nie mierzy zaufania. |
| [PPTAgent · PPTEval](https://arxiv.org/abs/2501.03936) | Wydobywa funkcje slajdów z przykładów. Ocenia treść, projekt i spójność. | Dobieraj wzorzec do zadania slajdu, np. porównania albo rekomendacji. |
| [PresentBench · preprint 2026](https://arxiv.org/abs/2603.07244) | Szczegółowe binarne kryteria dobrane do zlecenia. | Zbuduj kontrolną listę wymagań z briefu przed renderem. |
| [SlidesGen-Bench · EMNLP 2026](https://aclanthology.org/2026.emnlp-main.1482/) | Próba ilościowej oceny slajdów zestawionej z oceną ludzi. | Testuj wykrywanie wad układu na slajdach oznaczonych przez ludzi. |
| [Assertion–Evidence · ASEE](https://peer.asee.org/assertion-evidence-slides-appear-to-lead-to-better-comprehension-and-recall-of-more-complex-concepts.pdf) | W eksperymencie dydaktycznym nagłówek zdaniowy z dowodem pomógł przy trudniejszych pojęciach. | Zapytaj odbiorcę, jaki wniosek zapamiętał. Zbadaj osobno slajd decyzyjny. |

## Praktyka redakcyjna, narzędzia i artykuły

| Materiał | Co wnosi | Jak sprawdzić w kstack |
|---|---|---|
| [Mailchimp · Voice and Tone](https://styleguide.mailchimp.com/voice-and-tone/) | Głos pozostaje rozpoznawalny, ton zmienia się z sytuacją odbiorcy. | Wstrzymaj humor w komunikacie o utracie danych. |
| [Mailchimp · Social Media](https://styleguide.mailchimp.com/writing-for-social-media/) | Wspólny poradnik redakcyjny z zasadami kanałowymi. | Oddziel styl od zmiennych limitów platformy. |
| [Nielsen Norman Group · Four Dimensions](https://www.nngroup.com/articles/tone-of-voice-dimensions/) | Humor, formalność, szacunek i entuzjazm jako osie dyskusji. | Zamiast suwaka daj parę otwarć do wyboru. |
| [Google · Voice and tone](https://developers.google.com/style/tone) | Przystępna komunikacja techniczna. | Sprawdź, czy skrót znany autorowi rozumie odbiorca. |
| [GOV.UK · Identify user needs](https://guidance.publishing.service.gov.uk/writing-to-gov-uk-standards/plan-manage-content/identify-user-needs/) | Punktem wyjścia jest czynność czytelnika. | Zapisz, co ma umieć zrobić po przeczytaniu. |
| [Copyhackers · Review Mining](https://copyhackers.com/2014/10/amazon-review-mining/) | Pozyskiwanie języka problemu z opinii klientów. | Oddziel słowa klientów od obietnic produktu i stylu autora. |
| [Gov.pl · Prosty język](https://www.gov.pl/web/redakcyjne-abc/najwazniejsze-zasady-prostego-jezyka) | Polskie zalecenia dla tekstów informacyjnych. | Przeprowadź przegląd przeciążonych zdań i rzeczowników odczasownikowych. |
| [Jasnopis · standard](https://www.jasnopis.pl/prosty-jezyk/) | Punkt odniesienia dla zrozumiałości polszczyzny. | Przyjmij czytelność jako sygnał pomocniczy. Nie wygładzaj wszystkich gatunków. |
| [CLARIN-PL · Morfeusz 2](https://clarin-pl.eu/dspace/items/934d5894-b9a6-4c20-b6cb-41d76410760c) | Analiza morfologiczna polszczyzny. | Opcjonalnie policz fleksyjne warianty powtórzeń i uwzględnij wieloznaczności. |

## Książki i materiały autorów

| Materiał | Co wnosi | Jak sprawdzić w kstack |
|---|---|---|
| [Ann Handley · Everybody Writes, wyd. 2 · wydawca](https://www.wiley.com/en-us/Everybody%2BWrites%3A%2BYour%2BNew%2Band%2BImproved%2BGo-To%2BGuide%2Bto%2BCreating%2BRidiculously%2BGood%2BContent-p-9781119854166) | Proces pisania i redagowania treści marketingowych. | Rozdziel wersję roboczą od redakcji na głos. |
| [David Ogilvy · Ogilvy on Advertising · wydawca](https://www.penguinrandomhouse.com/books/124131/ogilvy-on-advertising-by-david-ogilvy/) | Reklama, badania i warsztat nagłówka. | Uzasadnij wybór nagłówka informacją ważną dla odbiorcy. |
| [Artur Jabłoński · Jak pisać, żeby chcieli czytać (i kupować) · wydawca](https://helion.pl/ksiazki/jak-pisac-zeby-chcieli-czytac-i-kupowac-copywriting-webwriting-artur-jablonski%2Cjakpiv.htm) | Polski copywriting i pisanie do sieci. | Przygotuj wariant dla polskiego czytelnika od początku po polsku. |
| [Joanna Wrycza-Bekier · Magia słów · wydawca](https://s.helion.pl/ksiazki/magia-slow-jak-pisac-teksty-ktore-porwa-tlumy-joanna-wrycza-bekier%2Cmagslo.htm) | Warsztat językowy i obrazowość. | Zamień abstrakcyjny opis w konkretną scenę, o ile źródło ją potwierdza. |
| [Chip i Dan Heath · Made to Stick · skrót autorów](https://heathbrothers.com/wp-content/uploads/resources/mts-made-to-stick-model.pdf) | Cechy zapamiętywanych idei. | Po lekturze poproś o odtworzenie głównej myśli. |
| [Jonah Berger · Contagious · wydawca](https://www.simonandschuster.com/books/Contagious/Jonah-Berger/9781451686579) | Przesłanki dzielenia się treścią. | Zapisz, komu i po co czytelnik przekaże wpis. |
| [Nancy Duarte · Resonate · e-book](https://www.duarte.com/resources/guides-tools/resonate-ebook//) | Prowadzenie narracji prezentacji z uwzględnieniem odbiorcy. | Zestaw stan obecny z możliwą zmianą, gdy sprzyja to decyzji. |
| [Nancy Duarte · Slidedocs · e-book](https://www.duarte.com/resources/guides-tools/slidedocs-ebook/) | Dokumenty slajdowe do samodzielnego czytania. | Usuń ścieżkę mówioną i sprawdź, czy nadal da się podjąć decyzję. |
| [Cole Nussbaumer Knaflic · Storytelling with Data · ćwiczenia i dane](https://www.storytellingwithdata.com/book/downloads) | Przykłady wizualizacji danych biznesowych. | Postaw pytanie do wykresu i sprawdź, czy odpowiedź da się odczytać. |
