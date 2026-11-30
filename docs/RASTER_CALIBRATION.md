# Podkłady rastrowe i kalibracja GCP

GeoStudio pozwala nałożyć skan mapy lub ortofotomapę **pod geometrią GEO-MAP** i
rysować na obrazie podobnie jak na kalce. Plik źródłowy `.MAP` pozostaje nietknięty.

## Import i kalibracja

1. Otwórz mapę `.MAP` i upewnij się, że jej współrzędne są poprawne.
2. W zakładce **Dane → Rastry → Dodaj raster** wybierz PNG, JPEG, TIFF lub BMP.
3. Jeśli obok obrazu istnieje `.tfw`, `.jgw`, `.pgw` lub `.wld`, podkład
   zostanie ustawiony według georeferencji z pliku world (automatyczny
   odczyt przy wyborze rastra; osobny przycisk nie jest potrzebny).
4. Bez pliku world otworzy się okno **Kalibracja rastra**. Kliknij szczegół
   na obrazie (np. narożnik budynku lub punkt graniczny), następnie kliknij
   **Wybierz odpowiednik na mapie** i wskaż ten sam punkt na mapie GEO-MAP.
   Powtórz dla kolejnych charakterystycznych punktów.
5. Po co najmniej trzech parach kliknij **Oblicz dopasowanie**, aby zobaczyć
   błąd RMS i odchyłkę każdego punktu. Zalecamy 6–10 par rozłożonych po całej
   powierzchni, nie tylko na jednym fragmencie.
6. **Zastosuj i zapisz podkład** nałoży raster pod wektory. W panelu **Rastry**
   można go ukrywać, usuwać i regulować krycie bez zmiany pliku MAP.

Główny widok pozostaje aktywny podczas kalibracji; okno kalibracji jest
niemodalne. Można przybliżać rastry kółkiem myszy, aby dokładniej wyznaczać
wspólne punkty.

## Dokładność

Wersja początkowa używa transformacji **afinicznej** (obrót, przesunięcie,
skala, ścinanie), dopasowanej metodą najmniejszych kwadratów dla 3+ par.
Wartości RMS i odchyłek są wyrażone w **jednostkach współrzędnych mapy** —
zazwyczaj metrach dla układów metrycznych. Nie zakładaj metrów, jeżeli dane
mapy używają innych jednostek.

Siedem punktów pomaga wykryć błędne dopasowanie, ale nie gwarantuje idealnej
zgodności, jeśli obraz ma lokalne zniekształcenia (zagięty papier, sfotografowana
pod kątem mapa, nierównomierna deformacja skanera). W takim przypadku potrzebna
jest później transformacja wielomianowa lub rubber-sheeting, nie samo dodanie
większej liczby punktów do modelu afinicznego.

## Trwałość i format

Ustawienia są przechowywane w osobnym pliku
`nazwa.MAP.geostudio.rasters.json`: ścieżki obrazów, punkty kontrolne,
macierze kalibracji, kolejność, widoczność i przezroczystość.

- Oryginalny MAP nie jest modyfikowany przez dodanie rastra.
- Brak obrazu po przeniesieniu projektu nie zatrzymuje odczytu mapy.
- Najwygodniej przechowywać rastry obok MAP; wtedy ścieżki w sidecarze są
  względne i działają po przeniesieniu całego katalogu.
- Format pliku world dotyczy centrów pikseli, a grafika Qt używa ich
  narożników — GeoStudio uwzględnia korektę pół piksela.

## Do testów przed pracą produkcyjną

Na kopii przykładowej mapy skalibruj raster z 7 parami i sprawdź pozycję
niezależnych punktów, których nie użyto do kalibracji. Zamknij i otwórz MAP,
sprawdź ponowne nałożenie obrazu, krycie oraz widoczność działek nad rastrami.
Sprawdź też, czy rysowanie i zaznaczanie działa nadal tak samo.


## Automatyczna kalibracja (2.0.117, GeoStudio 2.0)

Wczytaj raster i mapę z odpowiadającymi mu działkami 5216. W oknie Rastry
wybierz **Kalibruj automatycznie** lub użyj tego przycisku w
oknie kalibracji wizualnej. Analiza odbywa się lokalnie i nie korzysta z JGW,
OCR ani poprzedniej kalibracji. Niebieskie linie na obrazie przedstawiają
dopasowane wektory. Przed zastosowaniem sprawdź kilka odległych granic.
Odrzucenie propozycji nie zmienia poprzedniej kalibracji.

Algorytm szuka całego zwartego obrysu działek, skali i orientacji, a następnie
dopasowuje granice wewnętrzne. Nie jest przeznaczony do dowolnie przyciętych
fragmentów, fotografii z perspektywą ani silnie zdeformowanych skanów.
Przy niedostatecznym lub niejednoznacznym dopasowaniu wybierz kalibrację ręczną.
Wskaźnik zgodności jest udziałem próbek granic bliskich liniom rastra na
znormalizowanym podglądzie, a nie niezależnym błędem geodezyjnym.
Cztery punkty pomocnicze zapisują wynik w dotychczasowym formacie kalibracji;
nie są czterema osobno pomierzonymi GCP. Po ponownym otwarciu są tak oznaczane.
Drobną niepoprawność topologiczną można uwzględnić pomocniczo przy budowaniu
obrysu, bez jakiejkolwiek modyfikacji danych MAP.

Ograniczenia pierwszego wydania: 3–5000 zamkniętych obrysów, do 50 000 węzłów,
jeden zwarty obszar. Wstępny test na JÓZEFOWIE i przekształceniach tego rastra
nie zastępuje walidacji na innych obrębach.


### Rastery z uciętym brzegiem (2.0.118)

Gdy pełny kontur nie daje wiarygodnej propozycji, automat może skorzystać z
osobnego wariantu dla skanu uciętego przy jednym brzegu. Skala jest ustalana z
nieuciętego wymiaru, a geometria sprawdzana względem widocznej otoczki wypukłej,
obrysu i granic wewnętrznych w różnych częściach obrazu. Wymagane są co najmniej
75% próbek obrysu i 85% wszystkich próbek granic w obrębie obrazu oraz wysoka
zgodność widocznych linii. Nie jest to obsługa dowolnych wycinków. Wynik może
zostać odrzucony, gdy nie można jednoznacznie ustalić położenia. Podgląd pokazuje
brzeg ucięcia, zgodność widocznych linii i udział próbek znajdujących się w
obrębie obrazu; wciąż wymaga jawnego zatwierdzenia. Uciętych linii nie rysuje się
w marginesach podglądu. Dotychczasowy algorytm pełnego konturu ma pierwszeństwo.


### Ukośna krawędź papieru i ciemne marginesy (2.0.119)

Po niepowodzeniu dotychczasowych dopasowań pełnego konturu i pojedynczego
ucięcia względem krawędzi pliku automat może wykryć fizyczną krawędź kartki
wewnątrz JPG. Wymaga długiego prostego przejścia od ciemnego tła do jasnego
papieru, zgodnego z ucięciem skupiska linii. Robocza normalizacja tej jednej
krawędzi nie zmienia obrazu źródłowego; wynik jest przeliczany z powrotem do
jego współrzędnych pikselowych. Jeśli dodatkowe linie zniekształcają otoczkę,
wymagamy wyższej zgodności rzeczywistego obrysu i granic wewnętrznych,
również przy większej rozdzielczości i w odległych częściach obrazu. Podgląd
wskazuje ucięty brzeg kartki i nie oznacza samodzielnie mierzonej dokładności
geodezyjnej. Nadal wymagane jest zatwierdzenie. Niewyraźny brzeg, wiele
uciętych krawędzi, duży brak powierzchni albo niejednoznaczna propozycja
powodują odmowę. Rastery bez tego rodzaju marginesów zachowują poprzednią
ścieżkę dopasowania.


### Dopasowanie granic wewnętrznych i fragmentów (2.0.120)

Po niepowodzeniu dotychczasowych metod, przy zachowaniu limitu czasu i kontroli
geometrii MAP, dodatkowy wariant szuka orientacji i skali na podstawie układu
oraz kierunków granic wewnętrznych. Może wykryć zwarty, gęsty fragment pośród
rzadszych działek w większej mapie. Nie jest to dowolne wyszukiwanie małego
wycinka: wymagane są co najmniej 40% próbek granic i rozkład na większości
szerokości oraz wysokości obrazu, zgodność kierunków, brak bliskiej alternatywy
o istotnie innym położeniu oraz dodatkowa kontrola na skali do 2000 pikseli.
Przy niejednoznacznym pełnym dopasowaniu nadal odmawiamy. Propozycja pokazuje
udział widocznych próbek, zgodność na skali 1000 i dokładniejszą kontrolę
(odległość maksymalnie 3 piksele na skali 2000). Wynik z widocznością poniżej
85% albo dokładniejszą zgodnością poniżej 93% jest oznaczony jako wstępny.
Są to wskaźniki dopasowania linii, nie pomiar błędu geodezyjnego. Zawsze
wymagane jest jawne zatwierdzenie podglądu; nie zmieniamy obrazu ani danych MAP.
