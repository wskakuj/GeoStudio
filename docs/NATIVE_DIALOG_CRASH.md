# Awaria natywnego okna wyboru pliku

Zgłoszenie 2.0.110: po wybraniu pliku MAP cały program kończył działanie.
Windows Application Error 1000/APPCRASH 1001 wskazywał tcl86t.dll,
kod wyjątku 0x80000003. Jest to awaria biblioteki Tcl/Tk, nie potwierdzony
błąd parsera MAP. Prawdopodobna przyczyna: obiekty Tcl związane z wątkiem
logowania lub innymi wątkami pywebview.

## Zmiana

Wszystkie natywne okna wyboru mapy, rastra, bibliotek, zapisu i potwierdzenia
działają w oddzielnym procesie EXE. Proces pomocniczy ma wyłącznie mały
protokół wyboru pliku i nie uruchamia edytora ani autoryzacji. Nie odczytuje
wybranej mapy, nie zmienia źródła, nie wysyła danych do sieci. Dane dialogu
są wymieniane przez tymczasowe pliki JSON usuwane po zakończeniu.
Niepowodzenie procesu jest błędem wyboru pliku, a nie powodem zamknięcia
edytora. Główny proces zwalnia nieużywane obiekty Tk na wątku logowania
przed uruchomieniem edytora.

## Weryfikacja

Testy obejmują odpowiedź procesu, awarię 0x80000003, timeout, izolację
operacji i niezmienność MAP. Test spakowanego EXE uruchamia rzeczywisty
Tcl/Tk w procesie pomocniczym z wątku roboczego, bez konta i bez klikania.
Nie zastępuje testu interaktywnego na komputerze użytkownika.

Po zbudowaniu uwierzytelnionego preview z ai2/fix-native-dialog-crash
rozpakuj całość do nowego folderu. Otwórz GeoStudio, pozwól odtworzyć
zapamiętaną sesję. Otwórz kilka MAP, także ten, przy którym następowała
awaria. Sprawdź anulowanie okna, ponowne otwarcie, otwarcie kolejnej
zakładki, zapis kopii MAP i wybór rastra. Nie zastępuj plików bieżącej
instalacji wersją portable. Nie usuwaj tcl86t.dll, ustawień ani kluczy.
