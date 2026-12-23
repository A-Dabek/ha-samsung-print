# Testy i migracja

## Dwa wyniki oczekiwane od użytkownika

Dotyczą **obecnego** dodatku CUPS MaxWinterstein. W obu próbach użyj tego samego jednostronicowego PDF bez danych prywatnych, jednej kopii i karty IPP Print. Port 631, ścieżka `/printers/<rzeczywista-nazwa-kolejki>`, bez TLS, o ile polityka CUPS na to pozwala. Nie używaj konta administratora do drukowania.

| Próba | Host w IPP Print | Wynik / błąd |
|---|---|---|
| A. PDF przez LAN | IPv4 HA Blue, nie drukarki | **Oczekuje** |
| B. PDF przez loopback | `127.0.0.1` | **Oczekuje** |

Wpisz osobno: czy udało się dodać kolejkę, czy zgłasza PDF, czy wyszła poprawna kartka. Jeżeli integracja rozpozna ten sam identyfikator kolejki i odmówi drugiego wpisu, zanotuj konflikt zamiast stwierdzać awarię sieci. Nie powtarzaj wysyłki, gdy zadanie nadal czeka.

- **A lub B drukuje:** ścieżka PDF przez CUPS działa. Zachowaj ustawienia działającej kolejki jako punkt odniesienia.
- **Tylko jedna próba działa:** porównaj nasłuchiwanie, polityki dostępu, nazwę hosta i ścieżki. Wynik B nie decyduje o wykonalności nowego dodatku.
- **Żadna nie drukuje:** oddziel błąd połączenia z kolejką od odrzucenia formatu i błędu filtra. Zbierz komunikat IPP Print, formaty z diagnostyki **kolejki**, stan zadania i odpowiedni fragment logu CUPS. Strona testowa nie zastępuje testu PDF.

## Odbiór nowego dodatku

| Test | Kryterium |
|---|---|
| Budowa i instalacja | Obraz buduje się na ARM64 i uruchamia jako lokalny dodatek na HA Blue. |
| Walidacja | Błędne URI i URI zawierające dane logowania są odrzucane przed konfiguracją kolejki. |
| Łączność | Core łączy się po wewnętrznym DNS bez publikacji portu. W diagnostyce kolejki widnieje PDF. |
| Wydruk | Jedna poprawna kartka PDF z polskimi znakami i grafiką, następnie dokument wielostronicowy w prawidłowej kolejności. Sprawdź stan końcowy w karcie. |
| Odporność | Start z wyłączoną drukarką, przywrócenie sieci, ponowny start dodatku i HAOS nie powodują duplikacji kolejki ani wydruków. |
| Izolacja | Po zatrzymaniu starego CUPS jego panel i kolejka nie są dostępne z LAN na adresie HA. Nowy dodatek nie udostępnia panelu ani administracji IPP z sieci. Sprawdź też dostęp z innego dodatku. |
| Prywatność | Po zakończeniu zadania sprawdź brak zachowanego dokumentu w spoolu i brak danych dokumentu w logach. |
| Koszt | Porównaj oba dodatki osobno: RAM i CPU po 10 min bezczynności oraz szczyt podczas tego samego PDF. Zanotuj rozmiar obrazu i czas do pierwszej kartki. Nie traktuj wcześniejszych szacunków jako pomiarów. |

### Weryfikacja przed migracją

1. Lokalnie: `python3 -B -m unittest discover -s tests -v`. Na zatwierdzonym hoście ARM64: `docker build --platform linux/arm64 -t ha-samsung-print:accept .`. Start obrazu sprawdza konfigurację poleceniem `cupsd -t`; brak komunikatu o gotowości oznacza, że nie należy wysyłać dokumentu.
2. Na odizolowanym stanowisku testowym można użyć osobnego odbiornika IPP deklarującego `image/urf` oraz `urf-supported`, dostępnego pod prywatnym IPv4 poza mostem dodatku. Odbiornik MUSI zapisać wysłany strumień do inspekcji. Do kolejki wyślij tylko jedną kopię syntetycznego PDF i potwierdź dokładnie jeden odebrany dokument Apple Raster, nie sam sukces IPP.
3. Na tym stanowisku uruchamiaj `ipptool -T 5 "$IPP_URI" tests/ipp/pdf-capability.test` z dozwolonego adresu źródłowego: test ma przejść. Z kontenera na tym samym moście z innym adresem ma zostać odrzucony. Z dozwolonego adresu uruchom `ipptool -T 5 "$IPP_URI" tests/ipp/privileged-read.test`: ma być odmowa HTTP/IPP, nie timeout. `$IPP_URI` to adres kolejki testowanego dodatku, nie fizycznej drukarki.
4. Aby wysłać syntetyczny plik na stanowisku testowym, użyj `ipptool -T 10 -f test.pdf "$IPP_URI" tests/ipp/print-pdf.test`; polecenie wysyła dokument. Przerwij połączenie z odbiornikiem w osobnych próbach przed przesłaniem i w trakcie przesyłania. Nie wysyłaj pliku ponownie. Zweryfikuj liczbę odebranych dokumentów i brak ponownego przesyłania przez dodatek. Sprawdź oba tryby IPP urządzenia (bezpośredni Print-Job oraz Create-Job/Send-Document), a jeśli stanowisko to umożliwia, także odrzucenie transportu HTTP/1.0 przed przesłaniem dokumentu.

### Próby na docelowym HAOS

1. Z Core użyj formularza IPP Print z hostem podanym w logu dodatku. Zapisz: rozwiązaną nazwę, osiągalność, wynik odczytu atrybutów kolejki i obecność `application/pdf`. Przy niezgodności potwierdź adres źródłowy połączenia i porównaj go z bramą mostu Supervisora, zamiast publikować port.
2. Z innego zwykłego dodatku na moście sprawdź, że `Get-Printer-Attributes` nie działa. Z Core potwierdź, że operacje administracyjne IPP są niedostępne również przez `/printers/Samsung` i `/`, nie tylko przez `/admin`. Sprawdź brak panelu przez HTTP oraz brak dostępu z LAN na adresie HA po zatrzymaniu starego CUPS.
3. Przetestuj start z wyłączoną drukarką, jej dołączenie, a następnie zerwanie sieci podczas wysyłania jednego testowego zadania. Nie wysyłaj go ponownie. Zapisz liczbę kartek, stan w karcie i to, czy scheduler sam wznowił wysyłanie dokumentu. Powtórz próbę po restarcie i po zmianie `printer_uri` na inną testową drukarkę, jeśli jest dostępna.
4. Sprawdź, co pokazuje karta, gdy CUPS zdąży usunąć historię przed jej następnym odczytem. Potwierdź brak zachowanego dokumentu w spoolu i brak nazwy pliku w logach dodatku.

## Przełączenie i powrót

1. Zapisz lokalnie parametry starej kolejki i ustawienia karty. Poczekaj na opróżnienie kolejki. Nie usuwaj działającego wpisu.
2. Uruchom nowy dodatek i podłącz IPP Print do jego kolejki po wewnętrznym DNS. Sprawdź fizyczny wydruk. Zatrzymaj stary dodatek i wyłącz jego autostart, dopiero wtedy sprawdź ekspozycję w LAN.
3. W razie problemu sprawdź stan zadań, zatrzymaj nowy dodatek, uruchom poprzedni i przywróć poprzedni wpis karty oraz autostart. Usuń poprzedni dodatek dopiero po zaakceptowaniu działania nowego.
