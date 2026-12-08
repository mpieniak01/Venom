# ADR-005 — Mobilny Venom jako PWA przez prywatne HTTPS

Data 2026-12-08. Przyjęta decyzja, zweryfikowana w lokalnej instalacji Full/dev.
Dostępność w wydaniu zależy od wersji kodu Webu i transportu.

## Kontekst

Na telefonie użytkownik korzysta z tego samego Czatu 2.0 i Pilota co na
komputerze. Pilot odczytuje i zmienia stan urządzeń Smart Life. Life Dashboard
może też wysyłać dane Health Connect z telefonu. Wysyłka ma własne
uwierzytelnianie i kolejkę.

## Decyzja

1. PWA działa na istniejącym Webie pełnego Venoma. Manifest otwiera `/chat2`
   przy włączonym Czacie 2.0, a w pozostałych konfiguracjach `/`.
   Zainstalowana aplikacja działa online w trybie `standalone`. Web, API,
   silniki modeli i historia serwerowa pozostają wspólne. Odbiór HTTPS jest
   niezależny od zarezerwowanego środowiska `prod`.
2. Prywatne proxy LAN kończy TLS i zachowuje `Host` oraz `Origin`
   przeglądarki. UI, API i strumienie korzystają z jednego originu HTTPS.
   Proxy przekazuje ruch do istniejącego Webu przez loopback. API pozostaje
   prywatne, a wejście HTTPS jest ograniczone do prywatnego interfejsu
   oraz jego podsieci.
3. Dla zweryfikowanego wejścia współdzielonego kontrola pochodzenia używa
   dokładnego originu operatora dla hosta i portu żądania. HTTP i HTTPS używają
   odrębnych par host–port. Pozwala to zaakceptować poprawne żądanie HTTPS
   przy wewnętrznym połączeniu HTTP. Polityka operatora, ograniczenia mutacji
   środowiska i administracja dostępna z localhost obowiązują nadal. Wersję
   rdzenia aktualizujemy przed odbiorem powiązanej zmiany Smart Life przez HTTPS.
4. Dane Health Connect przyjmuje osobny odbiornik HTTPS. Life Dashboard
   podpisuje webhook przez HMAC i ufa certyfikatowi odbiornika niezależnie
   od zaufania przeglądarki do PWA. Odbiornik zapisuje dane w bazie aktywności
   środowiska. Pilot odczytuje tę bazę przez API panelu.

## Skutki i odbiór

Telefon i komputer korzystają z jednej instancji Venoma. Wejście PWA i odbiornik
aktywności mają własne certyfikaty. Przy `403 same_origin_required` sprawdź
origin panelu i przekazywany host. Przy pustym zakresie aktywności porównaj
czas ostatniego pomiaru, synchronizacji z telefonu i odczytu panelu. Podpisany
sygnał testowy sprawdza odbiornik bez zapisu pomiarów.

Odbiór lokalny objął Pilota na telefonie i import Health Connect widoczny
w zakresie 24 godzin. Pełne odtworzenie kolejki po przerwie, wysyłka cykliczna
po restarcie i instalacja PWA na kolejnych urządzeniach pozostają do odbioru.

[Instrukcja operatora](../STUDIO.md#pilot-na-telefonie-jako-pwa) ·
[Kontrakt dostępu LAN](../HTTP_LAN_ACCESS.md#https-dla-pwa-i-pilota) ·
[English ADR](../../adr/ADR-005-mobile-pwa-https.md)
