# GeoStudio Share — instalacja i bezpieczeństwo

GeoStudio Share to osobny, prywatny magazyn podglądów map i przeglądarka WWW **bez możliwości edycji**. Lokalny FastAPI GeoStudio nadal nasłuchuje wyłącznie na localhost, nie wolno go udostępniać publicznie.

## Dostępne funkcje

- Przycisk **Udostępnij** w głównym oknie i osobne okno **Moje udostępnienia**. Wybór jednej z otwartych map, ważności linku (1/7/30 dni lub bezterminowo), zakresu atrybutów i ewidencji.
- Migawka zamiast pliku MAP: geometrie i style kodów 5216/5214/5220/5230/5310/6900, opcjonalnie A1–A6 i TX.
- Ewidencja **opcjonalnie tylko powierzchnia działki i Ls w m²**. Żadne rekordy właścicieli, władających, adresów ani udziałów z importowanego Excela nie są kopiowane. Uwaga: swobodne pola A1–A6/TX mogą same zawierać dane wpisane przez operatora. Sprawdź zawartość przed publikacją.
- Kolorowanie ewidencyjne działek 5216 jest oddzielną, domyślnie wyłączoną opcją. Do migawki trafia tylko wyróżnienie poprzez wypełnienie, nie dane właścicieli. Kolor ujawnia wyróżnienie działki według klasyfikacji GeoStudio.
- Prywatny Cloudflare R2 (bez publicznego bucketu), D1 z listą udostępnień, weryfikacja podpisu ID tokenu Firebase i uprawnień użytkownika w Firestore na każdym żądaniu właściciela.
- Każde konto widzi tylko swoje linki; kopiowanie, wstrzymywanie, wznawianie i **usuwanie z odzyskaniem przestrzeni**. Limity początkowe 500 MB / 20 aktywnych linków na konto, 8 GB globalnie, 5 MB na jedną publikację.
- Wygasłe linki zwracają HTTP 410, a zadanie dzienne usuwa ich dane z R2. Usunięcie publikacji nie usuwa oryginalnego MAP z dysku.
- Bez serwera chmurowego można wyeksportować podgląd JSON i otworzyć go w niezależnej przeglądarce `geostudio/web_app/static/share/viewer.html` (lokalny plik, bez linku publicznego).

## Wdrożenie usługi — wymagane po stronie właściciela Cloudflare

Samo połączenie z GitHub nie daje dostępu do Twojego Cloudflare. Do czasu rzeczywistego wdrożenia Workera i przygotowania kompilacji desktopowej przycisk **Utwórz link** będzie niedostępny, ale eksport podglądu JSON działa.

1. Zainstaluj Node.js i zaloguj się do Cloudflare komendą `npx wrangler login` w katalogu `share/cloudflare`.
2. Utwórz prywatny bucket `geostudio-share-private` (`npx wrangler r2 bucket create geostudio-share-private`) i bazę `geostudio-share` (`npx wrangler d1 create geostudio-share`).
3. Wpisz otrzymany D1 database_id i **Firebase Project ID** w `wrangler.toml`. Nie wpisuj tokenów ani kluczy serwisowych do repozytorium.
4. Uruchom `npx wrangler d1 execute geostudio-share --remote --file=./schema.sql` oraz `npx wrangler deploy`. Sprawdź `https://<worker>.<account>.workers.dev/health`.
5. Ustaw adres Worker HTTPS jako **publiczną** zmienną `GEOSTUDIO_SHARE_URL` podczas budowy GeoStudio, analogicznie do istniejącej konfiguracji Firebase, i zbuduj nową wersję desktopową. Zmiana zmiennej po instalacji EXE nie wpływa na zamrożoną konfigurację.
6. Zaloguj się do GeoStudio online, opublikuj mapę testową i sprawdź wygenerowany link `/s/<id>`. Sprawdź, że inne konto nie widzi Twojej listy i nie może usuwać publikacji; po usunięciu link zwraca 410.
7. Zweryfikuj aktualny plan Cloudflare i limity. Nawet przy darmowych limitach R2 może wymagać dodania metody płatności; ograniczenia aplikacji nie są gwarancją zerowych opłat.

## Ważne ograniczenia

Pierwszy etap obejmuje migawki, **nie** synchronizację w czasie rzeczywistym. Brak zabezpieczenia linku hasłem, indywidualnych kont odbiorców, pomiarów, prywatnych rastrów/WMS i automatycznych aktualizacji pod dotychczasowym linkiem. Publiczny link można przekazać kolejnej osobie, a danych wyświetlanych w przeglądarce nie da się technicznie zabezpieczyć przed skopiowaniem. Renderer webowy upraszcza niektóre symbole i maski; zgodność z GEO-MAP trzeba przetestować na rzeczywistych mapach.

**Nie wdrażaj produkcyjnie danych ewidencyjnych, dopóki nie zweryfikujesz ustawień prywatności i nie wykonasz testów bezpieczeństwa.**

## S5: trwałe uwagi do mapy

- Autor przy tworzeniu **nowego** linku może włączyć uwagi. Domyślnie są wyłączone; dotychczasowe linki nadal działają, ale nie przyjmują uwag.
- Odbiorca wybiera obiekt, grupę (maks. 20 obiektów) albo pinezkę wewnątrz obszaru mapy, wpisuje podpis i wysyła tekst. Podpis jest deklaracją, a nie zweryfikowaną tożsamością. Zapis dotyczy konkretnej opublikowanej migawki, nie zmienia MAP. Limit to 100 uwag na publikację.
- Autor odczytuje uwagi w **Moje udostępnienia → Pokaż uwagi** po zalogowaniu. Odbiorcy z linkiem nie mogą przeglądać zapisanych uwag. Wstrzymanie i wygaśnięcie blokują wysyłkę; usunięcie publikacji lub jej wyczyszczenie po wygaśnięciu usuwa też uwagi. Wątki i powiadomienia w wydaniach obsługujących S6–S8 opisano niżej.
- Aktualizacja istniejącej instalacji: najpierw ponownie zastosuj idempotentne `share/cloudflare/schema.sql` do właściwej bazy D1. Następnie wdróż Worker z zasobami podglądu oraz zaktualizuj funkcję Pages zgodnie z `share/pages/README.md`. Aplikacja desktopowa z S5 musi być zbudowana z aktualnym adresem Workera. Nie usuwaj istniejących tabel ani magazynu map.
- Test na fikcyjnej mapie: opublikuj z włączonymi uwagami, otwórz nowy link Pages w oknie prywatnym, wyślij uwagę do obiektu i do pinezki. Odśwież obie sesje; właściciel powinien widzieć obie uwagi, odbiorca nie może ich odczytać. Sprawdź też zwykły link bez opcji, drugie konto i wstrzymanie publikacji.

## S6–S8: prywatny wątek, powiadomienia i miejsce uwagi

- Po wysłaniu nowej uwagi odbiorca dostaje **prywatny link do wątku**. Zapisany link pozwala odczytać odpowiedzi w innym oknie i dopisać wiadomość. Nie udostępniaj go innym. Zwykły link do mapy nie wyświetla cudzych wątków, a podpis odbiorcy nie jest potwierdzeniem tożsamości. Limit: 30 odpowiedzi na wątek.
- Właściciel odpowiada z GeoStudio. Dzwonek pokazuje nieprzeczytane uwagi i odpowiedzi, sprawdzane po starcie, po powrocie do okna oraz co 90 sekund przy otwartym programie online. Otworzenie wątku oznacza wyświetloną wersję jako przeczytaną; równocześnie nadesłana odpowiedź pozostaje nowa. To powiadomienia w programie, nie e-mail ani push przy zamkniętym GeoStudio.
- **Pokaż miejsce uwagi** przybliża zgodną otwartą mapę. Jeśli projekt jest zamknięty lub opublikowana geometria już się różni, otwiera miejsce w niezmiennej migawce publikacji, również dla właściciela wstrzymanego linku. Nie edytuje MAP. Uwaga S5 bez prywatnego linku pozostaje dostępna właścicielowi w trybie odczytu.
- Wdrożenie: przed aktualizacją Workera zastosuj i sprawdź trzy dodatkowe tabele z idempotentnego `schema.sql`: `share_note_guest`, `share_note_replies`, `share_note_seen`. Następnie wdróż Worker i funkcję Pages. Cofnięcie kodu nie wymaga usuwania tabel ani przywracania całej bazy.

## S9–S12: zarządzanie publikacjami, dostęp i archiwum

- W panelu można filtrować publikacje według stanu albo nieprzeczytanych uwag, zobaczyć liczniki i zmienić nazwę widoczną w panelu. Zmiana nazwy nie podmienia tytułu zapisanej migawki.
- Opcjonalny losowy kod dostępu chroni mapę i uwagi na obu adresach. Kopiuj go oddzielnie od linku. Po jednorazowym wyświetleniu kodu właściciel może wygenerować nowy, co unieważnia stary kod także dla linków do wątków. Przeglądarka zapamiętuje kod w bieżącej sesji. Zmiana kodu, wstrzymanie i usunięcie nie odzyskują pobranych wcześniej kopii.
- Limit na publikację: 100 uwag, 10 nowych uwag na 10 minut i 40 odpowiedzi na 10 minut, przy maksymalnie 30 odpowiedziach w jednym wątku. Przy rosnącym ruchu zweryfikuj zużycie usługi u dostawcy.
- Właściciel może pobrać archiwum uwag i odpowiedzi jako JSON lub CSV z panelu. CSV neutralizuje treści przypominające formuły arkusza. Archiwum nie zawiera kodu mapy, prywatnych kluczy wątków, danych logowania ani surowego pliku MAP. Pobierz je przed skasowaniem publikacji.
- Przed Workerem zastosuj również dodawaną tabelę `share_access_codes`. Po wdrożeniu Pages sprawdź świeżą publikację: bez kodu mapa jest niedostępna, prawidłowy kod otwiera mapę, zmiana kodu blokuje stary, a zwykły link nie udostępnia prywatnego wątku. Po zalogowaniu zweryfikuj dzwonek, odpowiedź, lokalizację, oba eksporty i wstrzymanie. Użyj fikcyjnej mapy i osobnego okna bez sesji właściciela.

## Rozpatrywanie uwag

- Dzwonek otwiera stałą listę wszystkich uwag. Filtry rozdzielają nieprzeczytane, rozpatrzone i oczekujące. Odczytanie wątku nie zmienia statusu rozpatrzenia; właściciel może go przełączać w obie strony. Status nie jest ujawniany odbiorcy.
- „Pokaż miejsce uwagi” podświetla wskazany obiekt, grupę lub pinezkę bez edycji mapy. W otwartej zgodnej mapie nakładkę usuwa Esc. W razie zmian geometrii program pokazuje miejsce w migawce publikacji.
- W przeglądarce przycisk „Prywatny wątek” jest na górnym pasku i otwiera osobne okno. Przycisk pojawia się po dodaniu uwagi lub po wejściu przez istniejący prywatny link.
- Przed wdrożeniem Workera zastosuj i sprawdź nową addytywną tabelę D1 `share_note_review`. Istniejące uwagi zaczynają ze statusem „Do rozpatrzenia”, bez zmiany ich historii odczytu ani odpowiedzi.


## Ortofotomapa w Viewerze

- Autor może pozwolić odbiorcy włączyć standardową ortofotomapę Geoportalu
  (GUGiK), jeśli ma potwierdzony układ mapy EPSG:2180 lub 2176–2179.
  Do nowej migawki trafia jedynie numer EPSG, nie plik zdjęcia ani adres WMS.
  Starsze linki i nowe udostępnienia bez tej opcji pozostają wyłącznie wektorowe.
- Podkład jest domyślnie wyłączony. Dopiero po zaznaczeniu warstwy przeglądarka
  wysyła do GUGiK współrzędne widocznej części opublikowanego obszaru. Bez
  danych logowania, kodu dostępu, prywatnego linku, geometrii i uwag. Nie
  udostępnia prywatnych podkładów i nie pozwala dodać własnego adresu WMS.
  Brak odpowiedzi Geoportalu nie blokuje mapy i narzędzi Viewera.
- Kolejność wdrożenia: najpierw Worker i jego zasoby, później wydanie Windows
  umożliwiające dodanie układu do nowej migawki. Nie potrzeba migracji D1,
  ponownego wdrożenia funkcji Pages, zmiany istniejących migawek ani zapisu
  zdjęć w R2. Usługa: [GUGiK — przeglądanie WMS i WMTS](https://www.geoportal.gov.pl/pl/usluga/uslugi-przegladania-wms-i-wmts/).
