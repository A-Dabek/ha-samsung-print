# HA Samsung Print — kontekst projektu

Cel: drukować PDF z telefonu lub komputera przez istniejącą kartę IPP Print w Home Assistant. Jeden lokalny dodatek HAOS ma zastąpić rozbudowany serwer CUPS MaxWinterstein. Użytkownik podaje adres drukarki raz. Bez skanowania sieci, instalacji sterowników na klientach i przełączania Wi-Fi.

**Stan: implementacja MVP, odbiór sprzętowy do wykonania.** Zobacz [instalację](../DOCS.md), [wyniki i testy](testy.md) oraz [specyfikację](specyfikacja.md). Nie usuwaj działającej kolejki przed odbiorem zamiennika.

## Środowisko i dowody

- HA Blue, `aarch64`, HAOS 18.4, Core 2026.12.2, Supervisor 2026.12.4. IPP Print (`wleonhardt/ha-ipp-print`) 0.12.4.
- Samsung M2020W w domowej sieci Wi-Fi. Diagnostyka IPP z 2026-12-23: `Samsung M2020 Series`, połączenie osiągalne, port 631, bez TLS, IPP 1.0/1.1/2.0. Host i ścieżka zanonimizowane. Nie zgaduj ścieżki.
- Drukarka zgłasza `image/urf`, `application/x-QPDL`, `application/octet-stream`. Nie deklaruje PDF, JPEG ani PNG. `octet-stream` nie gwarantuje wydruku PDF. Papier domyślny `iso_a4_210x297mm`, druk jednostronny. Brak szczegółów `urf-supported` w eksporcie.
- Bezpośrednie przesłanie PDF przez IPP Print napotkało problem z formatem. Integracja nie konwertuje plików. W dodatku MaxWinterstein użytkownik wybrał wykrytą drukarkę i model **IPP Everywhere**. Fizyczny wydruk strony testowej CUPS działa. To nie potwierdza jeszcze wydruku PDF z karty ani konkretnego formatu przesłanego po sieci.
- `Samsung` to proponowana nazwa kolejki, nie potwierdzona nazwa istniejącej kolejki. Jej adres w CUPS i adres fizycznej drukarki to dwie różne rzeczy.

## Materiały źródłowe

- IPP Print: [zgodność z kolejkami CUPS](https://raw.githubusercontent.com/wleonhardt/ha-ipp-print/HEAD/docs/compatibility.md), [diagnostyka](https://raw.githubusercontent.com/wleonhardt/ha-ipp-print/HEAD/docs/troubleshooting.md). Sprawdź zgodność bieżącej dokumentacji z zainstalowaną wersją.
- Obecny dodatek jako punkt odniesienia: [manifest](https://raw.githubusercontent.com/MaxWinterstein/homeassistant-addons/HEAD/cups/config.yaml), [obraz](https://raw.githubusercontent.com/MaxWinterstein/homeassistant-addons/HEAD/cups/Dockerfile), [konfiguracja CUPS](https://raw.githubusercontent.com/MaxWinterstein/homeassistant-addons/HEAD/cups/rootfs/etc/cups/cupsd.conf).
- [Filtr CUPS obsługujący Apple Raster](https://raw.githubusercontent.com/OpenPrinting/cups/master/filter/rastertopwg.c). Obecność kodu upstream nie dowodzi obecności filtra w wybranym obrazie.
- Nie publikuj danych logowania ani surowej diagnostyki. Zgłaszając problem, usuń z logów rzeczywiste adresy urządzeń i nazwy dokumentów.
