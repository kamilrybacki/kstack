# Odbiór lokalnego runtime v1

Plan testu ustalony przed implementacją. Zakres obejmuje zaufany checkout, wbudowane skrypty i syntetyczne odpowiedzi harnessu. Przykład roboczy to zmiana w kodzie CLI kstack. Brak publikacji i wywołań produkcyjnych.

| Przypadek | Warunek i czynność | Oczekiwany wynik |
|---|---|---|
| AC1 | W czystej instalacji wywołuję plan, potem zmieniam jeden bajt skryptu | Plan bez bazy i akcji, następny start odrzucony |
| AC2 | Po zapisaniu żądania wznawiam proces z aktualną odpowiedzią i powtarzam tę samą odpowiedź w drugim procesie | Jeden skutek i jeden zapis. Ponowienie odrzucone |
| AC3 | Odpowiadam na żądanie odbioru zmiany odpowiedzią z prototypu lub wcześniejszej rewizji | Brak przejścia, poprawne żądanie pozostaje aktywne |
| AC4 | Poprawny kod i dowody przechodzą kontrolę, budżet oraz review | ACCEPT, po wymaganej zgodzie raport PASS i kapsuła |
| AC5 | Brak uprawnienia, potwierdzenia, wymaganej recenzji, timeout albo niewiarygodny pomiar | BLOCKED, brak automatycznego powtórzenia działania |
| AC6 | Dowód błędu, następnie nowa rewizja bez poprawy albo wyczerpanie dwóch napraw | REPAIR, następnie STOP także po restarcie |
| AC7 | Odtwarzam dowody, potem zmieniam jeden zapis odpowiedzi | Odtworzenie bez efektów, modyfikacja wykryta |

Dla oceny narzutu mierzymy w izolacji plan i odczyt stanu oczekującego. Pierwsze wywołanie oddzielnie. Porównujemy dwie serie w jednym środowisku na identycznych plikach i zdarzeniach. 7 próbek po 10 wywołań. Eksperymentalny limit 100 ms na operację wynika z budżetu jednej sekundy na 10 lokalnych kroków bez czasu skryptów i modelu. Rozstęp większy od mediany oznacza brak podstaw do porównania. Porównanie powtarzalności nie dowodzi przyspieszenia względem wcześniejszej wersji.
