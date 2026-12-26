# Samsung Print — plan rozszerzeń

## Punkt wyjścia

Karta przyjmuje jeden PDF do 7 MiB. Ścieżka pozostaje: **karta → Home Assistant Core → kolejka CUPS → Apple Raster (`image/urf`) → M2020W**. Rozszerzenia mają zachować pojedynczą wysyłkę, brak automatycznego ponowienia przy nieznanym wyniku i brak trwałego przechowywania dokumentów.

- **Odczytano z testowanego M2020W (23.12.2026):** `image/urf`, `application/x-QPDL` i `application/octet-stream`; domyślnie A4, jednostronnie. Brak deklaracji obsługi PDF, JPEG i PNG przez samą drukarkę. `application/octet-stream` nie jest dowodem ich obsługi.
- **Niepotwierdzone:** pełna lista rozmiarów papieru, jakość i rozdzielczość, opcje druku oraz to, które parametry przechodzą całą ścieżkę. Atrybuty fizycznej drukarki i kolejki CUPS nie są równoważne.
- **Przed odbiorem rozszerzeń:** na docelowym HAOS zapisać osobno przyjęcie przez CUPS i fizyczne wyjście poprawnej strony. Powtórzyć dla wielostronicowego PDF-u. Przy utraconej odpowiedzi potwierdzić brak ponownej wysyłki.

## 1. Pliki inne niż PDF

**Pierwszy zakres: JPEG i PNG, po jednym obrazie na zadanie.** Karta rozpoznaje typ na podstawie zawartości i sprawdza, czy plik daje się wczytać. Dla obrazu wytwarza lokalnie w przeglądarce jednostronicowy PDF: domyślnie A4, dopasowanie bez przycinania i bez zmiany proporcji, z uwzględnieniem orientacji EXIF i białym tłem pod przezroczystością. Oryginał nie trafia do Core. Istniejący PDF przechodzi dotychczasową ścieżką.

- **Wejście → wynik:** lokalnie, bez zewnętrznych usług i CDN. Sprawdzić rozmiar wejścia i wymiary z nagłówka przed pełnym dekodowaniem; ustalić też limit czasu konwersji na podstawie pomiarów mobilnych. Gotowy PDF nadal maks. 7 MiB, a osobny limit rastra pozostaje bez zmian. Jeśli konwersja się nie uda, nie tworzyć zadania.
- **Później:** HEIC/WebP, TXT i formaty biurowe po pomiarach zapotrzebowania i kosztu konwersji. Nie oferować na podstawie samego rozszerzenia, nie przesyłać bezpośrednio do M2020W i nie konwertować dokumentów w usługach chmurowych.
- **Odbiór:** poziomy JPEG z EXIF, PNG z przezroczystością, uszkodzony plik i zbyt duży obraz; po każdej poprawnej próbie jeden PDF w kolejce; po błędzie zero żądań druku. Fizycznie potwierdzić po jednej oczekiwanej stronie dla JPEG i PNG.

## 2. Podgląd wydruku

**Podgląd renderuje dokładnie ten PDF, który ma zostać wysłany**, a nie oryginał obrazu lub swobodną miniaturę. Dla pliku PDF bez przekształceń renderuje wczytany plik. Otwarcie podglądu nie wysyła żądania druku.

- **Interfejs:** przycisk „Podgląd”, pierwsza strona i liczba stron, nawigacja dla wielostronicowego PDF-u. Na telefonie renderować bieżącą stronę, nie cały dokument naraz. Dobór lokalnego renderera po sprawdzeniu zgodności z HA, licencji, rozmiaru i kosztu na telefonie.
- **Spójność:** zmiana pliku lub opcji wpływających na układ unieważnia stary podgląd; karta używa jednego aktualnego wyniku przygotowania PDF-u. Błąd podglądu ma osobny komunikat. Podgląd pokazuje układ dokumentu, nie gwarantuje identycznych marginesów i odcieni na papierze ani sukcesu druku.
- **Odbiór:** PDF kilkustronicowy, obraz z obrotem, szybka zmiana dokumentu podczas renderowania i porównanie bajtów dokumentu pokazanego w podglądzie z wysłanym PDF-em. Brak połączeń z usługami zewnętrznymi; zwolnienie pamięci podglądu po zmianie dokumentu lub usunięciu karty.

## 3. Format papieru i opcje M2020W

**Najpierw pomiar, potem kontrolki.** W diagnostyce wewnętrznej dodatku odczytać osobno możliwości fizycznej drukarki i kolejki CUPS. Nie publikować kolejki, nie rozszerzać dostępności operacji administracyjnych i nie umieszczać adresu drukarki ani pełnego zrzutu IPP w publicznej odpowiedzi.

| Kandydat | Co odczytać lub sprawdzić | Warunek udostępnienia |
|---|---|---|
| Format papieru | `media-supported`, `media-default`, opcjonalnie `media-col-database`; `media-ready` jest wskazówką o załadowanym papierze, nie listą obsługiwanych formatów | A4 to zaobserwowany domyślny format. Każdy dodatkowy format musi mieć poprawny podgląd i wydruk na odpowiednim papierze. |
| Rodzaj papieru i podajnik | `media-type-supported`, `media-source-supported` i dopuszczalne kombinacje w `media-col-database`, jeśli dostępne | Tylko kombinacje przyjmowane przez kolejkę i sprawdzone na drukarce. Przy jednym dostępnym podajniku nie dodawać osobnego selektora. |
| Orientacja i dopasowanie | Geometria stron PDF-u, `orientation-requested-supported` i `print-scaling-supported`, jeśli dostępne | Obrót i skalowanie wykonać w jednej warstwie. Zacząć od opcji przygotowania dokumentu, jeśli podgląd i wydruk zachowują ten sam układ bez powtórnego obrotu lub skalowania przez CUPS. |
| Jakość i rozdzielczość | `print-quality-supported`, `printer-resolution-supported`, `urf-supported` i odpowiadające wartości domyślne | Zaoferować tylko wartości przełożone na filtr lub faktycznie respektowane przez drukarkę. Brak dowodu → brak kontrolki. |
| Kopie i druk dwustronny | `copies-supported`, `sides-supported`, ograniczenia kolejki oraz wynik próby fizycznej | W MVP pozostają jedna kopia i brak przełącznika druku dwustronnego. Kopie >1 tylko jako jedno zadanie po zmianie polityki kolejki i potwierdzeniu liczby kartek. Druk dwustronny tylko przy potwierdzonym wsparciu i poprawnym wydruku; nie symulować go przez dodatkowe wysyłki. |

- **Kontrakt:** jedna zweryfikowana lista opcji i wartości domyślnych z backendu; UI z niej buduje kontrolki, a Core odrzuca niedostępne wartości przed `Print-Job`. Lista ograniczona do wspólnych możliwości urządzenia, filtrów i polityki aplikacji; przy niedostępnej diagnostyce pozostawić dotychczasowy wydruk bez dodatkowych ustawień.
- **Wąskie gardło:** [`runtime/ipp-once`](../runtime/ipp-once) przekazuje tylko strumień Apple Raster; [`runtime/send_urf.py`](../runtime/send_urf.py) buduje nowe `Print-Job` bez atrybutów opcji. Ustawienie z Core nie trafia automatycznie do drukarki. Dla każdej opcji jawnie wybrać właściciela: przygotowanie PDF, filtr CUPS albo allowlista typowanych atrybutów na ostatnim odcinku. Po zmianie zachować jeden `Print-Job` o stałej długości i brak ponowienia po niejednoznacznej odpowiedzi.
- **Odbiór:** próbka IPP bez atrybutu, z nieobsługiwaną wartością i ze zmianą możliwości po konfiguracji; w każdej próbie UI i walidacja serwera używają tych samych reguł. Odbiornik testowy potwierdza parametry strumienia i pojedynczą wysyłkę; rzeczywisty M2020W potwierdza format papieru, orientację oraz działanie każdej włączonej opcji. Opcji ignorowanej po drodze nie publikować.
