# Porównanie map (pierwszy etap)

Otwórz dwie mapy MAP w osobnych zakładkach i kliknij **Porównaj mapy**
na pasku zakładek. Wybierz ręcznie przygotowany wzorzec i mapę sprawdzaną.
Domyślnie analizowany jest kod 5310. Można zmienić kod na 5216, 5220 lub 5230.

Analiza dotyczy bieżących, również niezapisanych, rekordów P, a nie
widocznych masek czy rastrowego podkładu. Nie zapisuje i nie modyfikuje map,
nie przesyła danych do sieci. Mapy muszą mieć ten sam metryczny układ
współrzędnych; przy nieznanym układzie pojawia się ostrzeżenie.

- Pokrycie wzorca: udział powierzchni referencyjnej pokrytej sumą poligonów
  sprawdzanych. Nakładki i duplikaty nie podwyższają wyniku ponad 100%.
  Wynik zagregowany jest ważony powierzchnią obiektów, nie sumą przestrzenną
  całej mapy; nakładające się obiekty wzorca liczymy osobno.
- IoU: pole przecięcia / pole sumy jednoznacznie dopasowanych par. ID i A1
  nie wpływają na dopasowanie. Próg IoU 0,50, jedna istotna relacja po obu
  stronach; istotne przecięcie to co najmniej 10% mniejszego obiektu.
- Podziały, scalenia i inne niejednoznaczne powiązania wymagają ręcznej
  oceny. Brak pokrycia oznacza brak przecięcia powierzchniowego.
- Obiekty poza wzorcem są tylko liczone: wzorzec może być częściowy.
- W jednoznacznych parach: A1, różnica pól (sprawdzana minus wzorzec),
  liczba punktów konturu bez powtórzonego punktu zamknięcia oraz dyskretny
  Hausdorff granic. Ostatni wskaźnik jest odległością obliczoną dyskretnie,
  nie gwarancją maksymalnej dokładności geodezyjnej.
- Zaznaczenie wyniku pokazuje obrysy w jednakowej skali. W niejednoznacznych
  przypadkach widoczne jest do 8 obiektów o największym przecięciu ze wzorcem,
  bez sugerowania poprawnego dopasowania. Podgląd może zostać uproszczony;
  obliczenia nie używają uproszczenia.

Limity na mapę: 5000 obiektów wybranego kodu, 250 000 punktów P.
Otwarte, niepoprawne i mające ponad 5000 punktów P obiekty są pomijane
z licznikiem. Maks. 100 000 par obwiedni; przekroczenie limitu kończy
analizę komunikatem zamiast niepełnego wyniku. Maks. 300 najgorszych
wierszy w interfejsie, liczniki dla całej przeanalizowanej grupy.
Obliczenie Hausdorffa pomijane przy iloczynie liczby punktów ponad 2 mln.
Raport odnosi się do migawek rewizji, nie jest certyfikatem zgodności MAP.
Wzorców użytkownika nie dodajemy do repozytorium.
