# Specyfikacja MVP

## Przepływ danych

Telefon → karta IPP Print → HA Core → IPP do wewnętrznej kolejki CUPS → konwersja driverless → IPP do Samsunga po Wi-Fi.

| Granica | Kontrakt |
|---|---|
| Core → dodatek | Nazwa DNS dodatku nadana przez Supervisor, TCP 631, ścieżka `/printers/Samsung`. Host należy zweryfikować z Core i wypisać wraz ze ścieżką w instrukcji. |
| Dodatek → urządzenie | Bezpośredni URI IPP drukarki z działającej konfiguracji. Preferowany stały adres przez rezerwację DHCP. |
| Interfejs użytkownika | Obecna integracja i karta IPP Print. Bez nowej integracji, panelu WWW, Ingress ani usług HA. |

### Adresowanie

- Dodatek MUSI działać we własnej sieci kontenera, bez `host_network` i bez publikacji portów na hoście. CUPS ma nasłuchiwać na interfejsie osiągalnym dla Core; sam loopback kontenera nie wystarczy. `127.0.0.1` w Core nie wskazuje na ten dodatek.
- Przed właściwą implementacją potwierdź mechanizm DNS i trasę z Core w używanej wersji Supervisora. Nie zakładaj konkretnego prefiksu hosta ani stałego IP kontenera. Brak DNS wymaga diagnozy, nie automatycznego wystawienia portu w LAN.
- Jedno pole konfiguracji: `printer_uri`. Przed instalacją odczytaj **Connection** w szczegółach drukarki w CUPS. Jeżeli to `dnssd://…` lub nazwa `.local`, ustal rzeczywisty host, port i ścieżkę zasobu IPP z bezpośredniego wpisu IPP Print lub rekordu usługi `rp`. Nie kopiuj adresu kolejki pośredniej. Nie zakładaj, że mDNS działa w odizolowanym kontenerze.
- Waliduj URI przed użyciem: w MVP `ipp`, prywatny adres IPv4 drukarki, jawna ścieżka, port 631 domyślnie. Odrzuć dane logowania, fragmenty, parametry zapytania, znaki kontrolne i adresy wskazujące na samą kolejkę. Przekazuj argumenty bez interpretacji powłoki.

## Implementacja w kolejności

1. Przygotuj lokalny dodatek HAOS dla `aarch64`: manifest, odtwarzalny obraz, konfigurację CUPS, uruchamianie i instrukcję instalacji pod `/addons/ha-samsung-print/`. Zweryfikuj aktualny schemat manifestu przed budową.
2. Dobierz minimalny wspierany zestaw CUPS 2.x, backend IPP, narzędzia administracji lokalnej oraz filtry PDF → raster → URF. Sprawdź rzeczywiste zależności wybranej dystrybucji i dostępność filtrów na ARM64. Bez SpliX, Samby, Avahi, zbioru sterowników producentów i konta z sudo. Nie implementuj ręcznie kodera URF.
3. Uruchom scheduler pod nadzorem. Zarządzaj kolejką przez lokalne gniazdo Unix. Utwórz jedną udostępnioną kolejkę `Samsung` z modelem `everywhere`. Nazwę i ścieżkę wyprowadzaj z jednej stałej. Użyj domyślnych możliwości urządzenia, bez wymuszania niezgłoszonych opcji mediów.
4. Konfiguracja HAOS jest źródłem prawdy. Start i zmiana URI MUSZĄ być idempotentne. Nie twórz duplikatów, nie przekierowuj starych zadań na nowy adres. Gdy urządzenie śpi lub jest offline, ponawiaj wykrycie możliwości z ograniczoną częstotliwością, bez pętli restartów. Nie wysyłaj automatycznie ponownie zadań o nieznanym wyniku.
5. Potwierdź, że kolejka deklaruje `application/pdf` i fizycznie drukuje dokument. JPEG i PNG sprawdź osobno. Brak pełnej obsługi obrazów nie blokuje MVP PDF. Jeśli konwersja zawodzi, porównaj filtry, możliwości IPP i URI z działającym dodatkiem przed rozważeniem SpliX.

## Ograniczenia bezpieczeństwa

- Wyłącz interfejs WWW, rozgłaszanie i zdalną administrację. Zablokuj również administracyjne operacje IPP niezależnie od ścieżki HTTP. Bez domyślnych haseł. Zezwól tylko na operacje drukowania i odczytu wymagane przez IPP Print. Zweryfikuj polityki z rzeczywistego adresu źródłowego Core.
- Brak mapowania katalogu konfiguracji HA, USB, uprawnień uprzywilejowanych, dostępu do API HA i Supervisora. Nie przyznawaj dostępu całej sieci lokalnej przez `@LOCAL`. Sieć wewnętrzna nie zapewnia izolacji od innych dodatków; sprawdź możliwość ograniczenia dostępu do Core i opisz rzeczywisty zakres zaufania.
- Wyłącz zachowywanie plików i historii ukończonych zadań. Sprawdź wpływ na odpytywanie o status przez IPP Print. Ogranicz rozmiar i liczbę zadań oraz czas przechowania oczekujących plików. Zdefiniuj zachowanie nietrwałej kolejki po restarcie i poinformuj użytkownika przed restartem.
- Loguj gotowość, błędy połączenia i filtra bez treści dokumentów, nazw plików i sekretów. IPP bez TLS nie szyfruje dokumentów w LAN. Nie zakładaj obsługi IPPS przez urządzenie.
