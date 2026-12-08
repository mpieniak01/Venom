# Wejście HTTP i HTTPS w zaufanym LAN

Domyślny profil pozostaje `secure`. `trusted_lan` włączaj jawnie dla
sparowanej instalacji w zaufanej sieci Private. HTTP nie szyfruje tokenów ani
nie uwierzytelnia kryptograficznie tożsamości. Nadal obowiązują tokeny tras,
deadline, limity, polityka mutacji środowiska i deduplikacja poleceń.

## Kontrakt i konfiguracja

Pasywne, nieuwierzytelnione `GET /api/v1/transport/identity` zwraca:

```json
{"protocol_version":1,"peer_id":"0123456789abcdef0123456789abcdef","service_role":"venom","operator_access":"trusted_lan"}
```

Kontrakt v1 wymaga UUID zapisanego jako 32 małe znaki hex, bez myślników.
ID powstaje raz w `data/transport/identity.json`, w istniejącej przestrzeni
`STORAGE_PREFIX`. `VENOM_TRANSPORT_IDENTITY_FILE` może wskazać trwałą lokalizację.
Zachowaj plik po restarcie i zmianie IP. Korupcja, nadmierny rozmiar i symlink
oznaczają odmowę zamiast cichego wygenerowania nowego ID. Przed wysłaniem tokenu
porównaj identity z jawnie sparowanym `expected_peer_id`. ID boot/sesji nie jest
trwałą tożsamością instalacji.

Ustaw te same wartości w API i launcherze frontendu:

```dotenv
VENOM_OPERATOR_ACCESS=trusted_lan
VENOM_LAN_ORIGINS=http://localhost:3300,http://127.0.0.1:3300,http://venom-host:3300
API_PROXY_TARGET=http://127.0.0.1:8800
```

Originy są dokładne, bez końcowego slash, ścieżki, poświadczeń i wildcardów.
Dodaj tylko nazwy/adresy faktycznie używane przez operatora. Nazwy w przykładzie
są symboliczne. Sprawdź DNS routera z Windows, WSL, Pi i telefonu; nie zakładaj
działania `.local` we wszystkich środowiskach. API pozostaje prywatne; publikuj
wyłącznie wejście panelu. Nie wystawiaj 8800 przez Windows portproxy ani inny relay.

Standardowe `npm run dev`, `dev:turbo` i `start` korzystają z
`scripts/serve-with-proxy.mjs`. Launcher zajmuje port panelu, uruchamia Next
na prywatnym, tymczasowym porcie loopback i strumieniuje `/api/*`, `/ws/*`
bezpośrednio do `API_PROXY_TARGET`. Rewrite Next nie jest już proxy.
Zachowaj to wejście również w produkcji; nie publikuj prywatnego portu Next.
W trybie dev allowedDevOrigins Next zawiera wyłącznie nazwy hostów z jawnych
VENOM_LAN_ORIGINS dla trusted_lan, bez wildcardów; dotyczy to fontów i HMR.

Next wyprowadza `NEXT_PUBLIC_TRANSPORT_PROFILE` z `VENOM_OPERATOR_ACCESS`.
Przy buildzie produkcyjnym ustaw profil także podczas kompilacji. W LAN API
przeglądarki używa względnych URL, a event/audio WS originu panelu, również
przy starych publicznych URL API/WS w konfiguracji. Serwerowy fallback API to
8800. Generyczny Make przekazuje faktyczne PORT (domyślnie 8000), zamiast
zakładać port profilu Full. Jawne API_PROXY_TARGET i wartości wybranego pliku
dotenv zachowują pierwszeństwo; build produkcyjny również czyta ten plik.
`VENOM_PROXY_MAX_BODY_BYTES` domyślnie wynosi 64 MiB i ogranicza zarówno
zadeklarowane, jak i chunked uploady bez buforowania ich w całości.

## Operator i administracja localhost

Wejście usuwa dostarczone nagłówki forwarded/tożsamości klienta i zapisuje własne
metadane transportu. API przyjmuje je wyłącznie od proxy loopback. W LAN odrzuca
nieznany Host/Origin oraz publiczny adres źródła. MJPEG, SSE i WS zachowują
strumieniowanie, backpressure i anulowanie upstreamu; JPEG nie jest transkodowany.
Proxy nie ponawia POST/zadań/ARM/ruchu.

Windows portproxy traci pierwotny adres TCP klienta. Dlatego **każde żądanie
wspólnego wejścia LAN, także localhost:3300, ma prawa operatora**. Konfiguracja,
backupy i inna administracja localhost pozostają niedostępne z tego wejścia.
Do administracji służy niewystawione lokalne API. Fałszywy Host/Origin i
`X-Forwarded-For: 127.0.0.1` nie nadają praw administratora.

Gdy panel jest otwarty pod skonfigurowanym adresem loopback, wybrane żądania
administracyjne trafiają bezpośrednio do lokalnego `API_PROXY_TARGET`.
Wspólne wejście nadal stosuje politykę operatora. Dodaj dokładny lokalny
origin panelu do `VENOM_LAN_ORIGINS` dla CORS. Port lokalnego API pozostaw
niedostępny z LAN.

Moduł może jawnie korzystać z
`venom_core.api.transport_access.require_operator_request(request)`, zachowując
własne tokeny i guard mutacji środowiska. Niemigrowane operacje localhost
pozostają zablokowane na wspólnym wejściu. Profil nie włącza globalnej
administracji zdalnej.

Publiczny kontrakt frontendu:

```ts
import { createBrowserUuid, getMicrophoneCapability } from "@/lib/optional-modules/transport";
```

Helper UUID zachowuje RFC 4122 v4 przez CSPRNG `getRandomValues`, gdy HTTP nie
udostępnia `randomUUID`; nie używa `Math.random`. Mikrofon przeglądarki wymaga
HTTPS lub localhost. Dla HTTP LAN ekran głosu pokazuje ograniczenie PL/EN/DE
i blokuje nagrywanie z przeglądarki. Panele, JPEG/MJPEG i osobny tor audio
urządzenia pozostają dostępne.

## HTTPS dla PWA i Pilota

Zweryfikowany lokalnie projekt opisuje [ADR-005](adr/ADR-005-mobile-pwa-https.md).

W lokalnym wdrożeniu Full/dev Caddy kończy TLS i przekazuje żądania do
istniejącego wejścia Webu. Przeglądarka korzysta z jednego adresu HTTPS
dla UI, `/api/*` i strumieni. Web i API mogą komunikować się dalej przez HTTP
na loopbackie. Na Windows z WSL NAT opublikuj port HTTPS wyłącznie na adresie
prywatnego interfejsu LAN. Reguła zapory obejmuje TCP na tym porcie, profil
**Private** i klientów `LocalSubnet`. Telefon ufa certyfikatowi dla używanej
nazwy lub adresu IP. Instrukcję dla użytkownika zawiera
[Pilot na telefonie jako PWA](STUDIO.md#pilot-na-telefonie-jako-pwa).

Dodaj dokładny adres HTTPS, np. `https://venom-host:3443`, do
`VENOM_LAN_ORIGINS` dla Webu i API. Proxy TLS zachowuje `Host` i `Origin`
przeglądarki. Dla HTTP i HTTPS użyj różnych portów lub nazw hosta, żeby jedna
para host–port miała jeden skonfigurowany origin. Przy niejednoznacznej parze
kontrola zgodności pochodzenia odrzuca żądanie.

Dla zweryfikowanego wejścia współdzielonego
`venom_core.api.transport_access.is_same_origin_request` porównuje
`Origin` z dokładnym originem skonfigurowanym dla danego hosta i portu.
Sprawdzenie korzysta z metadanych zweryfikowanego proxy. Walidacja TLS odbywa
się na wejściu HTTPS. Polityka `require_operator_request`, ograniczenia
zapisu środowiska i dostęp administracyjny przez localhost obowiązują nadal.

Jeśli Pilot odczytuje urządzenia, a polecenie zwraca `403 same_origin_required`,
porównaj adres otwarty na telefonie z wpisem `VENOM_LAN_ORIGINS` i sprawdź,
czy proxy przekazuje `Host` i `Origin`. Przy poprawnej konfiguracji celowo
nieprawidłowa wartość `state` w żądaniu `POST /api/v1/smart-home/devices/{id}/power`
z właściwego originu powinna dać `422` bez wykonania polecenia. Inny
skonfigurowany origin pozostaje odrzucany z `403`. To pozwala odróżnić
kontrolę dostępu od późniejszego potwierdzenia stanu przez Home Assistanta.

## Zarządzane wejście Windows / WSL NAT

Uruchamiaj `scripts/Manage-VenomLanEntry.ps1` w Windows PowerShell.
Helper nie zmienia globalnej sieci WSL, nie restartuje usług, nie skanuje
podsieci i niczego nie instaluje. Jawnie wybierz istniejącą dystrybucję
i aktywny interfejs **Private**. `Inspect` jest tylko odczytem:

```powershell
.\scripts\Manage-VenomLanEntry.ps1 -Mode Inspect -Distribution Ubuntu-Venom -InterfaceAlias Wi-Fi -ExpectedPeerId 0123456789abcdef0123456789abcdef -Json
```

Preferowany `TargetMode localhost_relay` wskazuje zweryfikowany relay Windows
localhost, więc nie wymaga zmiany listenerów WSL ani celu po restarcie WSL.
Jeżeli relay jest niedostępny, `-TargetMode wsl_ip` odczytuje adres wyłącznie
wskazanej, już uruchomionej dystrybucji; wymaga osiągalnego listenera WSL.
Helper odmawia przy niejednoznacznych adresach i sprawdza identity, rolę,
wersję, profil oraz oczekiwany peer przed wystawieniem wejścia.

`Apply`, `Reconcile`, `Remove` i rejestracja zadania wymagają podwyższonego
PowerShell. Udany Inspect nie oznacza podwyższonych praw ani odbioru z LAN.
Istniejący niezarządzany wpis, nawet o takim samym celu, jest konfliktem;
jego osobny przegląd należy do operatora. Helper nie przejmuje ani nie zmienia
cudzych reguł/mapowań, nie uruchamia sam IP Helper i nie zmienia kategorii sieci.

```powershell
.\scripts\Manage-VenomLanEntry.ps1 -Mode Apply -Distribution Ubuntu-Venom -InterfaceAlias Wi-Fi -ExpectedPeerId 0123456789abcdef0123456789abcdef
.\scripts\Manage-VenomLanEntry.ps1 -Mode Reconcile -Distribution Ubuntu-Venom -InterfaceAlias Wi-Fi -ExpectedPeerId 0123456789abcdef0123456789abcdef
.\scripts\Manage-VenomLanEntry.ps1 -Mode Remove -Distribution Ubuntu-Venom -InterfaceAlias Wi-Fi
```

Domyślny stan to `%LOCALAPPDATA%\Venom\lan-entry\panel.json`. Własność dotyczy
`EntryName`, dokładnego zapisanego mapowania i nazwanej reguły firewalla.
Reguła dopuszcza tylko wybrany adres/interfejs, port TCP, profil Private oraz
klientów LocalSubnet. Reconcile aktualizuje własny adres LAN po DHCP i adres WSL
w trybie `wsl_ip`. Cudze lub zmienione mapowanie nie jest usuwane.

Automatyczne odtwarzanie wymaga sprawdzonej kopii skryptu w trwałej lokalizacji
Windows i `-RegisterTask` z Apply/Reconcile. Powstaje jedno zadanie bieżącego
zalogowanego użytkownika z najwyższymi prawami, co minutę, bez równoległych
instancji. Nie wykonuje pracy aplikacji i nie otwiera wejścia przed osiągalnością
sparowanego identity z profilem LAN. Remove usuwa wyłącznie własne zadanie.
Przy odtwarzaniu/rollback zachowaj StateFile i EntryName.

Sprawdź rzeczywisty listener Windows, następnie identity i UI z osobnego klienta
LAN przez trwałą nazwę. Odbierz localhost, PC LAN, telefon, compute Pi, świeże
MJPEG/SSE, faktyczny WS i spoofing nagłówków. Po kontrolowanej zmianie adresu
LAN/WSL wykonaj Reconcile i zmierz odzyskanie; mock nie zastępuje fizycznego
odbioru. Kartę pod starym liczbowym IP trzeba ponownie otworzyć przez nazwę.

## Rollback

Usuń tylko własne wejście LAN przez Remove, przywróć poprzednie URL/profile
transportu i połącz nowe sesje. Zachowaj identity, TTL tokenów, wybory operatora
i storage. Reconnect nie ponawia poleceń, nie uruchamia kamery/modelu i nie
uzbraja robota.
