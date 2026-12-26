# Peerweft 0.3

Prototyp bezpośredniej wymiany danych między sparowanymi komputerami w LAN. Obsługę aplikacji opisuje START.txt. Wersja robocza z 26 grudnia 2026 r. Nazwa robocza, bez rejestracji domeny ani znaku.

## Uruchomienie ze źródeł

Użyj Pythona 3.12 w osobnym środowisku. Przenośny moduł peerweft.wasm jest gotowy. Nie trzeba instalować kompilatora do uruchomienia tej wersji.

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python launch.py
```

Na Windows po utworzeniu środowiska użyj .venv/Scripts/python.exe zamiast python. Na Linux wymagane są środowisko graficzne i systemowe biblioteki uruchomieniowe Qt. Na serwerze bez monitora można wykonać testy.

## Kompilowanie i testy

Blood 0.0.23, clang 19 i wasm-ld 19. Skrypt tworzy natywną bibliotekę dla bieżącego systemu oraz moduł WebAssembly bez importów hosta. Na Apple Silicon i Windows dołączone paczki używają tego drugiego przez Wasmtime. Dołączony win.c z build-launcher.sh buduje launcher Windows przez clang i lld-link. Skrypty nie pobierają zależności.

```sh
sh build.sh
python -m unittest -v
PW_WASM=1 python -m unittest -v
PW_WASM=1 python gui_test.py
```

Na Windows zmienne środowiskowe ustawia się w procesie wywołującym. gui_test.py uruchamia okno Qt poza ekranem, 3 lokalne węzły testowe i wymusza loopback. Weryfikuje ogłoszenia mDNS, komunikację, plik i pauzę. Potwierdzenia po stronie testowych węzłów są automatyczne. Dane w testach są tymczasowe. Test GUI zapisuje obraz w /tmp/gui.png na Linux. PEERWEFT_HOME zmienia lokalizację profilu. Nigdy nie używaj jednego katalogu z dwóch procesów.

## Zmiany w 0.3

Logika przeniesiona do Blood jest wspólna dla biblioteki natywnej i wersji WebAssembly. Python zapewnia obsługę systemu, GUI, pętle wejścia/wyjścia i warstwę wywołań. UI używa QtSvg do wyświetlenia SVG generowanego w Blood.

- protocol.blood dekoduje i ponownie koduje wiadomości według konkretnych typów, odrzuca m.in. nieprawidłowe rozmiary, nazwy, porty, identyfikatory oraz odpowiedzi o złych typach. Przechowujemy oryginalny format JSON w ramkach. Python przekazuje dane do silnika i zamienia jego wynik na obiekty aplikacji.
- engine.blood prowadzi stan transferu wraz z jego wznowieniem i potwierdzeniem, pamięta 2048 identyfikatorów zdarzeń w buforze przypisanym do węzła, sprawdza ogłoszenia i wybiera adres po długości prefiksu interfejsu. Steruje też harmonogramem kontroli dostępności, kopiowaniem i ponawianiem zadań kolejki. Dane sesji są przekazywane w buforach należących do hosta. Kolejka jest trwała, opóźnienie ponowienia zeruje się po restarcie.
- map.blood tworzy rysunek w formacie SVG na podstawie bieżącego stanu. Zawiera ikony, ścieżki, wskaźniki postępu i animację. Qt obsługuje ekran, rozmiar tekstu, zaznaczanie i upuszczanie plików.
- Plik compatibility.py przyjmuje ścieżkę do rozpakowanego kodu źródłowego wersji 0.2. Test lokalnie uruchamia poprzedni węzeł, paruje go z 0.3 i sprawdza wymianę wiadomości oraz plików w obu kierunkach. Używaj wyłącznie własnej zaufanej kopii 0.2.

## Implementacja

- main.blood zawiera nagłówek protokołu, limity, reguły kolejności, porcjowanie, walidację nazw, klasyfikację dostępności, dopuszczanie transferu oraz reguły przekazywania zdarzeń.
- wire.py łączy kod Blood z Pythonem. wasmcore.py zapewnia drugą ścieżkę wykonania. Nagłówek zawiera 2 bajty PW, wersję, typ i 32-bitową długość big endian. Dane są JSON UTF-8 lub binarnym fragmentem do 256 KiB. Każde żądanie otwiera własne połączenie TLS.
- node.py obsługuje gniazda IPv4, mDNS, TLS, certyfikaty, żądania i przesyłanie plików. Ogłoszenia _peerweft._tcp.local. zawierają nazwę, ID i porty, nie są źródłem zaufania.
- desktop.py obsługuje okno PySide6, zasobnik i potwierdzanie operacji. extras.py zawiera kolejkę, kopie plików i odczyt baterii BLE. Proces obsługuje sieć również w zasobniku. Nie jest usługą systemową.
- Zasady kanałów są lokalne. Do pięciu kroków, deduplikacja ostatnich 2048 identyfikatorów w pamięci, bez gwarancji dostarczenia. Nazwy subskrybowanych kanałów są dostępne sparowanym urządzeniom. Pośrednik może czytać i modyfikować treść. Mapa pokazuje bezpośrednie połączenia, nie rekonstruuje całej topologii.

## Granice zaufania i zakres

Węzły mają samopodpisane certyfikaty EC na rok. Pierwsze parowanie jest osobnym połączeniem TLS bez wcześniejszego zaufania. Zgodność całego kodu porównaj na fizycznych ekranach. Potem wymagany jest certyfikat klienta i kontrolowany jest odcisk certyfikatu partnera. Odwołanie zaufania działa lokalnie. Brak automatycznej rotacji. Przed wygaśnięciem zapisz potrzebne dane i przygotuj nowy profil. Treść czatu, baza aktywności, klucze i pliki są lokalne. Nie publikuj profilu. Aplikacja nasłuchuje na interfejsach IPv4. Przeznaczona do zaufanego LAN i niesensytywnych danych testowych.

Mechanizm kopii jest jednokierunkowy i pomija podkatalogi. Nie ma scalania konfliktów, synchronizacji usunięć, obsługi QUIC, multipleksacji w jednym połączeniu, NAT traversal, przekaźnika internetowego, pełnego proxy GATT, prywatnego resolvera DNS ani zdalnego uruchamiania zadań. Nie przeprowadzono audytu bezpieczeństwa ani testu na fizycznym BLE, macOS lub Windows. Podpisy systemowe i notaryzacja nie są dołączone.

## Paczki testowe

Wersje desktopowe zawierają lokalne kopie zależności Pythona i Qt wraz z metadanymi dystrybucji. Windows korzysta z CPython Embeddable 3.12.10 x64, macOS z python-build-standalone 3.12.16 arm64. Zależności i ich pliki licencyjne znajdują się w katalogach środowisk wykonawczych. Qt/PySide są ładowane dynamicznie. Kody źródłowe bibliotek udostępniają m.in. https://download.qt.io/official_releases/qt/ oraz https://code.qt.io/cgit/pyside/pyside-setup.git/. Przed dystrybucją publiczną przeprowadź przegląd zależności, licencji i podpisów.

## Współtworzenie projektu

Przed wysłaniem zmian uruchom testy opisane powyżej. W pull requeście podaj system operacyjny, sposób sprawdzenia zmian i wynik testów. Do zgłoszeń używaj fikcyjnych nazw urządzeń i danych testowych. Nie dołączaj profilu, kluczy, certyfikatów ani historii rozmów.

## Licencja

Kod projektu Peerweft jest dostępny na licencji [Apache License 2.0](LICENSE). Zależności zachowują własne licencje.
