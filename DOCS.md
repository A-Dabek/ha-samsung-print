# HA Samsung Print

Lokalny dodatek HAOS dla `aarch64`. Istniejąca karta IPP Print wysyła PDF przez Home Assistant Core do kolejki `Samsung`. CUPS dobiera konwersję na podstawie możliwości drukarki i przekazuje wydruk przez IPP. Dodatek nie publikuje portu na hoście i nie udostępnia panelu WWW.

## Instalacja

1. W starym CUPS otwórz szczegóły działającej drukarki i odczytaj **Connection**. Potrzebujesz adresu **fizycznego urządzenia**, nie adresu starej kolejki. Przy `dnssd://…` lub `.local` ustal prywatny IPv4, port i ścieżkę zasobu IPP z działającego wpisu bezpośredniego lub pola `rp` usługi. Zarezerwuj adres w DHCP.
2. Wybierz sposób instalacji:
   - **GitHub:** dodaj adres publicznego repozytorium w **Sklep → ⋮ → Repozytoria** i zainstaluj **HA Samsung Print**.
   - **Lokalnie:** skopiuj `config.yaml`, `Dockerfile`, `.dockerignore`, `DOCS.md` i katalogi `runtime/` oraz `docs/` do `/addons/ha-samsung-print/`. Odśwież sklep i zainstaluj lokalny **HA Samsung Print**.
3. Ustaw tylko `printer_uri`: `ipp://<prywatny-IPv4>[:<port>]/<rzeczywista-ścieżka-IPP>`. Bez podania portu używany jest 631. Nie wpisuj loginu, hasła, nazwy `.local`, parametrów ani adresu pośredniego CUPS.
4. Uruchom dodatek przy włączonej drukarce. Poczekaj na komunikat o gotowości kolejki. W IPP Print dodaj nowy wpis; pozostaw stary dostępny do powrotu.

| Pole IPP Print | Wartość |
|---|---|
| Host | Nazwa z komunikatu gotowości; przy lokalnej instalacji oczekiwana `local-ha-samsung-print.local.hass.io` |
| Port | `631` |
| Ścieżka | `/printers/Samsung` (rozróżnia wielkość liter) |
| TLS | Wyłączony |
| Hasło | Puste |

Przepływ konfiguracji IPP Print działa w **Core**, więc pomyślny odczyt możliwości z tego formularza potwierdza połączenie z właściwego środowiska. Sprawdź `application/pdf` w diagnostyce **nowej kolejki**, przed wysłaniem testowego pliku. Adresu wewnętrznego nie testuje się z telefonu, a `127.0.0.1` w Core nie jest adresem dodatku.

## Diagnostyka połączenia

- Brak gotowości kolejki → sprawdź stan drukarki, rzeczywisty port i ścieżkę zasobu IPP. Dodatek ponawia odczyt możliwości bez restartowania kontenera.
- Błąd DNS lub dostępu mimo gotowości → potwierdź nazwę i trasę **z Core**. Administrator dysponujący już konsolą hosta HAOS może wykonać w kontenerze `homeassistant` standardowe odpytywanie DNS (`socket.getaddrinfo`) i próbę TCP (`socket.create_connection`) dla hosta z tabeli; sama próba TCP nie dowodzi, że ACL przyjmuje IPP. Nie publikuj portu na LAN w ramach diagnozy.
- Supervisor 2026.12.4 nadaje nazwę na podstawie pełnego sluga dodatku i tworzy alias `.local.hass.io`. Core pracuje w sieci hosta i dociera do oddzielnego mostu Supervisora. Reguła CUPS przyjmuje tylko adres bramy mostu jako oczekiwane źródło Core; sprawdź rzeczywiste źródło na docelowym HAOS. Jeśli nie pasuje, nie poszerzaj reguły do całej podsieci.
- Kontenery na mostku z innym adresem nie mają dostępu do IPP. Reguła adresowa nie rozróżnia Core od innych procesów hosta ani dodatków używających jego sieci. Po zatrzymaniu starego CUPS sprawdź z LAN, że port HA nie udostępnia starej kolejki. Zaufana sieć drukarki jest wymagana: zwykły IPP nie szyfruje dokumentów.
- Walidacja `printer_uri` nie zastępuje zapory ruchu wychodzącego. Jeśli drukarka jest w osobnej sieci, politykę routera ustaw tak, by dopuszczała do niej wymagany ruch IPP; nie otwieraj portu na hoście HAOS.
- Dodatek nie używa API Home Assistant ani Supervisora i nie prosi o ich uprawnienia. Supervisor 2026.12.4 sam montuje standardowe gniazdo per aplikacja, nawet bez tokenu TCP; dostęp pozostaje ograniczony przez politykę Supervisora. Brak uprawnień API nie oznacza braku tego montowania.

## Zmiana adresu, restart i prywatność

- Przed restartem lub zmianą `printer_uri` poczekaj na zakończenie zadań. Zapisz opcję i zrestartuj dodatek: kolejka jest odtwarzana i nie przenosi oczekujących zadań na nowy adres.
- Kolejka obsługuje maksymalnie dwa zadania i jedną kopię na zadanie; limit żądania to 8 MiB. Zadania starsze niż pięć minut są usuwane podczas kontroli wykonywanej co 15 sekund. Oczekujący spool i pliki filtra zajmują pamięć tymczasowego systemu plików.
- Po utracie połączenia lub restarcie nie ponawiaj ręcznie zadania o nieznanym wyniku, dopóki nie sprawdzisz drukarki. Drukarka może mieć już dokument we własnej pamięci.
- CUPS nie zachowuje dokumentów ani historii po zakończeniu. Karta może nie zdążyć odczytać stanu końcowego; sama integracja IPP Print przechowuje niezależnie metadane swojej historii aktywności, w tym nazwy plików.
- Nie włączaj w CUPS logowania diagnostycznego dokumentów. Testuj przy użyciu plików bez danych prywatnych.

## Odbiór i powrót

Wykonaj [testy i przełączenie](docs/testy.md) przed usunięciem starego dodatku. Najpierw PDF: jedna kartka z polskimi znakami i grafiką, potem plik wielostronicowy. JPEG i PNG sprawdź osobno. Sam odczyt formatu PDF lub wydruk strony testowej CUPS nie potwierdza fizycznego wydruku PDF przez kartę.

Obraz używa przypiętej migawki pakietów, także bezpieczeństwa. Aktualizację zabezpieczeń należy wprowadzać przez świadome odświeżenie bazy i migawki oraz powtórzenie odbioru. Nie ma automatycznych aktualizacji pakietów w działającym dodatku.
