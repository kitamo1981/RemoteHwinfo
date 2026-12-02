# Audyt wydajności animacji Stan PC

## Pomiar odświeżania panelu

Porównanie z wersją 15 archiwum. Obie wersje dostały identyczne dane dla dwóch konfiguracji, CPU z iGPU oraz CPU z osobną kartą NVIDIA. Każda próbka odpowiadała odstępowi 2 s i zawierała 400 procesów, 8 rdzeni, 16 wątków, 3 dyski i aktywny transfer sieciowy. W próbie z tabelą poza ekranem wykresy sieci również były poza ekranem.

Test uruchamiał kod panelu w Node.js 24.22.3 z symulowanym DOM, widocznością elementów i płótnem. Po 30 próbkach rozgrzewki mierzono 180 odświeżeń w sześciu partiach. Poniżej podano mediany z trzech uruchomień. Czas obejmuje wykonanie JavaScriptu z operacjami na symulowanym DOM. Do pomiaru obciążenia GPU, malowania, płynności i całkowitego użycia CPU potrzebny jest profil przeglądarki na komputerze wyświetlającym panel.

| Konfiguracja | Tabela procesów | Przed, ms / próbkę | Po, ms / próbkę | Spadek |
| --- | --- | ---: | ---: | ---: |
| APU | Poza ekranem | 1,892 | 0,382 | 80% |
| APU | Na ekranie | 1,912 | 0,580 | 70% |
| Osobna karta GPU | Poza ekranem | 1,875 | 0,302 | 84% |
| Osobna karta GPU | Na ekranie | 1,853 | 0,545 | 71% |

| Operacja podczas 180 próbek | Przed | Po |
| --- | ---: | ---: |
| Wstawienia do tabeli procesów na ekranie | 72 000 | 2 000 |
| Wstawienia do tabeli procesów poza ekranem | 72 000 | 0 |
| Zapis wymiarów płócien przy stałej wielkości okna, APU | 1 800 | 0 |
| Zapis wymiarów płócien przy stałej wielkości okna, osobna GPU | 1 440 | 0 |
| Rysowanie wykresów z siecią poza ekranem, APU | 900 | 540 |
| Rysowanie wykresów z siecią poza ekranem, osobna GPU | 720 | 360 |

## Analiza animacji i zachowania w tle

- Ruchome ścieżki PCB, PCIe, RAM i SSD używają ok. 30 zmian położenia impulsu na sekundę. Wątki CPU dodatkowo zachowują górny limit 28 pozycji na cykl. Rzeczywista liczba odmalowań zależy od przeglądarki.
- Usunięto filtry rozmycia SVG na ruchomych impulsach. Kolory sygnałów, kierunki transmisji, przebieg tras oraz zmienność tempa zależna od obciążenia są nadal renderowane.
- Animacje lokalne są wstrzymywane po przewinięciu grafiki poza ekran. Trasy między podzespołami są wstrzymywane, gdy żadna z połączonych grafik nie jest widoczna.
- Karta w tle wstrzymuje animacje i cykliczne zapytania. Po powrocie do karty panel od razu pobiera nową próbkę. Aktywna karta nadal odpytuje monitor co ok. 2 s, a monitor zbiera dane niezależnie od widoczności panelu.
- Wykresy zapisują historię przy aktywnej karcie i rysują się po powrocie na ekran. Tabela procesów pobiera ostatni zestaw danych po przewinięciu do niej. Test sprawdza aktualny ranking, kolejność i filtrowanie procesów, widoczność tras APU i PCIe oraz zatrzymywanie i wznawianie zapytań.

## Powtórzenie pomiaru

Po rozpakowaniu poprzedniej i bieżącej wersji przekaż skryptowi ścieżki do katalogów zawierających plik `app.js`.

```sh
node audyt-animacji.cjs ścieżka/do/starego/Stan-PC ścieżka/do/nowego/Stan-PC
```

Wynik `ms` to mediana czasu odświeżenia w jednej serii. `processMoves` liczy operacje wstawienia do tabeli, w tym przestawienia istniejących wierszy. `canvasResets` liczy zapisy szerokości i wysokości płócien. `canvasDraws` liczy odświeżenia treści płócien.
