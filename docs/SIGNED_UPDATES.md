# Podpisane aktualizacje GeoStudio od 2.0.110

## Konfiguracja jednorazowa przed wydaniem 110

Użyj istniejącego lokalnego Pythona z biblioteką cryptography (np. środowiska
administratorów), a NIE Cloudflare, Firebase ani klucza licencji offline.

    python tools/windows/generate_update_keys.py "%USERPROFILE%\GeoStudioAdmin\updates"

Polecenie w CMD. W PowerShell zamiast tego:
    python tools/windows/generate_update_keys.py "$env:USERPROFILE\GeoStudioAdmin\updates"

Dwa pliki powstaną lokalnie poza repozytorium. Zachowaj kopię prywatnego
klucza w bezpiecznym miejscu. Nie publikuj go, nie wklejaj do czatu.
W GitHub Settings → Secrets and variables → Actions:

- Secrets: GEOSTUDIO_UPDATE_SIGNING_KEY = zawartość update-private.txt
- Variables: GEOSTUDIO_UPDATE_PUBLIC_KEY = zawartość update-public.txt

Nie zastępuj klucza przy kolejnym wydaniu. Jego publiczna część jest na
stałe umieszczona w instalatorach; zmiana wymaga zaplanowanej migracji
zaufania. Klucz prywatny otrzymuje tylko krok podpisujący w ręcznie
uruchamianym workflow wydania. Nie jest częścią programu ani instalatora.

## Publikacja i użycie

Po zaliczonych testach scal zmiany z main. Uruchom Build GeoStudio Windows
release from main z source_ref=main i tagiem bieżącej wersji (v2.0.111 dla
poprawki awarii Tcl/Tk). Najpierw można
zbudować kandydat bez zaznaczenia publish. Publikacja wymaga poprawnego
klucza publicznego w spakowanym EXE oraz pasującego prywatnego klucza.
Po teście aktualizacji poprzedniej opublikowanej wersji (110 → 111)
workflow podpisuje dokładny, już testowany
instalator i publikuje komplet trzech plików: EXE, SHA256SUMS.txt,
GeoStudio2-update.json. Weryfikuj ustawienia wydania, zanim zaznaczysz publish.

109 ma wyłączony aktualizator, więc 110 instalujemy ręcznie, bez odinstalowania
starej wersji. Od 110 edytor sprawdza nowsze podpisane wydania przy starcie
oraz po kliknięciu numeru wersji. Pobiera instalator po zgodzie użytkownika
i kontroli niezapisanych map. Od wersji 2.0.112 jedno automatyczne
sprawdzenie odbywa się po starcie, a spóźniona odpowiedź nie przerywa pracy
(pozostaje żółty znacznik wersji). Ręczne sprawdzenie jest nadal możliwe.
Okno aktualizacji pokazuje rzeczywisty postęp bajtowy i etap weryfikacji.
Po potwierdzeniu program blokuje nowe operacje zapisu/edycji, a po pobraniu
zweryfikowanego instalatora zwyczajnie zamyka swoje okno. Dopiero po
zakończeniu pętli GUI uruchamia pomocnika instalacji. Inne uruchomione
instancje nie są zamykane siłą — pomocnik informuje o konieczności zapisania
i zamknięcia ich w ciągu 10 minut. Po sukcesie uruchomi tę samą instalację.
Anulowanie lub błąd pobierania usuwa pliki tymczasowe i odblokowuje edytor.
Przy aktualizacji ze starszej wersji 110/111 obowiązuje jeszcze poprzednie
okno aktualizacji i ręczne zamknięcie programu.

## Zakres ochrony

Ed25519 podpisuje kanoniczny manifest: repozytorium, kanał uwierzytelnionych
wydań Windows, wersję, nazwę, rozmiar i SHA-256 instalatora. Klient korzysta
tylko z ustalonego repozytorium GitHub, odrzuca niepodpisane, zmienione i
starsze wersje, weryfikuje sumę po pobraniu i jeszcze raz przed uruchomieniem.
Wersje portable i deweloperskie nie aktualizują się automatycznie.
Nie ma wymuszonej instalacji ani zamykania innych sesji.

To nie jest podpis Authenticode Windows ani DRM. Nie chroni przed
modyfikacją klienta na komputerze użytkownika lub przejęciem konta GitHub
z prawem modyfikacji zaufanego workflow i użycia sekretów. Chroń dostęp do
repozytorium, włącz 2FA, ogranicz uprawnienia do main i sekretów Actions.
Nigdy nie uruchamiaj podpisywania z niezaufanego kodu.
