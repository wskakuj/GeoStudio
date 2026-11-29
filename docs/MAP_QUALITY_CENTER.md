# Centrum kontroli mapy

Otwórz mapę MAP i wybierz **Kontrola mapy → Centrum kontroli**. Raport
obejmuje bieżącą kopię roboczą w danej zakładce (również obiekty poza
aktualnym kadrem), nie zmienia oryginału i nie zapisuje zmian.

## Zakres i wyniki

Domyślny zakres to obsługiwane kody 5216, 5220, 5230, 5310. Możesz ograniczyć
analizę do jednego kodu. Nakładki, duplikaty geometrii, szczeliny i wspólne
węzły porównywane są wyłącznie wewnątrz tego samego kodu — pokrywanie się
działek, użytków i wydzieleń z różnych warstw może być prawidłowe.

- Pilne: niezamknięty obrys, błędna geometria, identyczny obrys, brak
  jednoznacznego ID. Kontrola ID dotyczy obiektów poligonowych; nie jest
  walidatorem wszystkich rekordów pliku MAP.
- Do sprawdzenia: nakładki, wąskie i małe zamknięte szczeliny, brak
  odpowiadającego węzła, powtórzony kolejny punkt P, brak A1 wydzielenia 5310.
- Informacje: opcjonalne powtarzające się A1 w wydzieleniach 5310. Ten sam
  numer może prawidłowo występować wielokrotnie, także w odrębnych działkach.
  Nie jest to dowód błędu ani podstawa usunięcia poligonu.

Wybierz rodzaj z licznikiem, wyszukaj w wyświetlonych wynikach po ID/A1,
kliknij zgłoszenie albo użyj Poprzedni/Następny. Obrys i lokalizacja są
zaznaczone na mapie. Dla A1 użyj Edytuj A1, dla geometrii Edytuj węzły.
Usunięcie duplikatu wymaga wskazania konkretnego obiektu, równych atrybutów
i natywnego stylu, unikalnych ID oraz potwierdzenia; nadal sprawdź jego
znaczenie i style dodatkowe. Ctrl+Z cofa edycję. Żadna naprawa nie jest
wykonywana automatycznie. Po zmianie mapy raport staje się nieaktualny —
ponów kontrolę przyciskiem odświeżenia. Nie uruchamiamy pełnego skanu po
każdym ruchu wierzchołka.

## Limity i interpretacja

Maksymalnie 25 000 obiektów, 150 000 par, 1 mln testów węzłów, 600
zwróconych wyników danego zakresu/typu. Bardzo złożone kontury i duże grupy
mogą nie przejść wszystkich testów węzłów lub zamkniętych szczelin.
Program wyraźnie odróżnia częściową analizę od pełnej analizy z ograniczoną
listą wyników. Zmiana rodzaju przy ograniczonej liście pozwala pobrać wyniki
tego rodzaju. Zawężenie do jednego kodu zmniejsza obciążenie i liczbę zgłoszeń.

Tolerancje zachowują poprzednie wartości: wspólny węzeł 1,5 mm, wąska
szczelina do 25 mm, nakładka powyżej 0,002 m². Zamknięte szczeliny
0,0005–3 m² są tylko wskazówkami (np. enklawa może być prawidłowa).
Raport nie jest certyfikatem zgodności geodezyjnej. Nie sprawdza jeszcze
kompletności pokrycia całej działki 5216 przez wydzielenia ani jakości
odczytu rastra względem skanu. Te kontrole wymagają osobnych reguł i
referencyjnych map.
