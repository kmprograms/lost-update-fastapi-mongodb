**Polski** | [English](README.en.md)

# Race Conditions w FastAPI + MongoDB

Demonstracja utraconej aktualizacji (lost update) we wzorcu read-modify-write oraz sposobu jej naprawy przy pomocy blokady optymistycznej. Projekt uruchamia dwa równoległe żądania HTTP do tego samego dokumentu i pokazuje różnicę między zapisem bezwarunkowym a zapisem warunkowym z rewizją dokumentu.

Pełny opis problemu wraz z osią czasu zdarzeń w bazie znajduje się w [TEORIA.md](TEORIA.md).

## Scenariusz

Konto użytkownika ma mechanizm blokady po nieudanych logowaniach. Pięć nieudanych prób w oknie piętnastu minut zakłada blokadę, a każda kolejna próba wydłuża jej czas. Reguła jest zaimplementowana poprawnie w [app/rules.py](app/rules.py).

Równolegle działają dwa niezależne procesy:

- worker uwierzytelniania rejestruje piątą nieudaną próbę i zakłada blokadę,
- endpoint API zmienia nazwę wyświetlaną użytkownika i nie wie nic o blokadach.

Oba czytają ten sam dokument, modyfikują go w pamięci i zapisują. Jeśli zapis jest bezwarunkowy, ten drugi nadpisuje cały dokument stanem sprzed decyzji o blokadzie. Blokada znika, licznik wraca do czterech, oba żądania zwracają 200 i nikt nie dowiaduje się o utracie danych.

## Dwie wersje tego samego kodu

| | Wersja z błędem | Wersja poprawna |
|---|---|---|
| Prefiks endpointów | `/broken` | brak |
| Model | `BrokenUser` | `User` |
| Kolekcja | `broken_users` | `users` |
| Zapis | `save()`, czyli `$set` całym stanem z pamięci | `save_changes()`, czyli `$set` samym diffem |
| Filtr zapisu | tylko `_id` | `_id` plus `revision_id` |
| Konflikt | niewykryty, ciche nadpisanie | `RevisionIdWasChanged`, ponowienie, a po wyczerpaniu prób HTTP 409 |

Wersja poprawna opiera się na dwóch ustawieniach Beanie w [app/models.py](app/models.py). `use_state_management` zapamiętuje stan odczytany z bazy, dzięki czemu zapis wysyła tylko zmienione pola. `use_revision` dokłada `revision_id` do dokumentu i do filtra każdego zapisu, więc zapis nie dochodzi do skutku, gdy dokument zmienił się od czasu odczytu.

Logika ponawiania znajduje się w [app/service.py:27](app/service.py#L27). Każda próba zaczyna się od świeżego odczytu, więc mutacja pracuje na aktualnych danych. Między próbami jest wykładniczy backoff.

## Wymagania

- Python 3.14
- [uv](https://docs.astral.sh/uv/)
- Docker (dla MongoDB)

## Uruchomienie

1. Wystartuj bazę:

   ```bash
   docker compose up -d
   ```

2. Zainstaluj zależności:

   ```bash
   uv sync
   ```

3. Uruchom API w pierwszym terminalu:

   ```bash
   uv run uvicorn app.main:app
   ```

4. Uruchom demo w drugim terminalu:

   ```bash
   uv run python demo.py
   ```

Demo zakłada konto, doprowadza je do czterech nieudanych prób, a następnie wysyła dwa równoległe żądania. Robi to dwa razy, raz na wersji z błędem i raz na wersji poprawnej. Asercje w [demo.py](demo.py) sprawdzają, że w wersji z błędem licznik faktycznie wraca do czterech, a w wersji poprawnej oba zapisy przetrwały.

Oczekiwany wynik:

```
=== CZĘŚĆ A: .save() gubi dane ===
  wynik: display_name='Krzysztof' failed_attempts=4 locked_until=None
  >> Licznik wrócił do 4, blokady nie ma. Atakujący ma kolejne próby.

=== CZĘŚĆ B: revision + save_changes + retry ===
  wynik: display_name='Krzysztof' failed_attempts=5 locked_until=2026-...
  >> Oba zapisy przetrwały. Konto zablokowane, nazwa zmieniona.
```

## Sterowanie oknem wyścigu

Każdy endpoint modyfikujący przyjmuje parametr `hold_ms` (0 do 5000). Wstawia on sztuczne opóźnienie między odczytem a zapisem, co poszerza okno, w którym może dojść do przeplotu. Bez niego wyścig i tak jest możliwy, ale trafienie w niego przy ręcznym testowaniu jest kwestią przypadku.

Demo ustawia `hold_ms=100` dla workera i `hold_ms=300` dla profilu, dzięki czemu kolejność zapisów jest deterministyczna: worker zapisuje pierwszy, profil drugi i nadpisuje jego decyzję.

## Podgląd komend wysyłanych do MongoDB

Gdy `LOG_MONGO_COMMANDS=true`, listener z [app/monitoring.py](app/monitoring.py) loguje każdą komendę zapisu. Widać w nim, czy filtr zawiera `revision_id`, ile pól idzie w `$set` oraz czy zapis znalazł dokument:

```
SAVE | NO GUARD | filter: _id=...a1b2
     | 5 fields | $set: email=..., display_name='Krzysztof', failed_attempts=4, ...

SAVE | REVISION | filter: _id=...c3d4, revision_id=...e5f6
     | 1 fields | $set: display_name='Krzysztof'
     | -> n=0  <-- CONFLICT
```

Wiersz `NO GUARD` z pięcioma polami to dokładnie ten mechanizm, który gubi cudze zapisy. Wiersz `REVISION` z `n=0` to wykryty konflikt, po którym następuje ponowienie.

## Endpointy

| Metoda | Ścieżka | Opis |
|---|---|---|
| POST | `/users`, `/broken/users` | zakłada konto |
| GET | `/users/{id}`, `/broken/users/{id}` | odczytuje konto |
| PATCH | `/users/{id}/profile`, `/broken/users/{id}/profile` | zmienia `display_name` |
| POST | `/users/{id}/failed-login`, `/broken/users/{id}/failed-login` | rejestruje nieudaną próbę logowania |

Dokumentacja interaktywna: http://127.0.0.1:8000/docs

## Konfiguracja

Zmienne środowiskowe czytane z pliku `.env` przez [app/config.py](app/config.py):

| Zmienna | Domyślnie | Opis |
|---|---|---|
| `MONGO_URI` | wymagana | adres MongoDB |
| `MONGO_DB_NAME` | `race_demo` | nazwa bazy |
| `LOG_MONGO_COMMANDS` | `false` | logowanie komend zapisu |
| `API_URL` | `http://127.0.0.1:8000` | adres, pod który uderza `demo.py` |

`API_URL` celowo używa adresu liczbowego zamiast nazwy `localhost`. Nazwa rozwiązuje się na dwa adresy, `127.0.0.1` oraz `::1`, a klient HTTP zgodnie z Happy Eyeballs próbuje najpierw IPv6. Uvicorn nasłuchuje tylko na IPv4, więc pierwsza próba przepada i klient wraca na IPv4 po około 250 ms. To opóźnienie rozsuwa równoległe żądania i maskuje wyścig.

## Struktura projektu

```
app/
  config.py      konfiguracja ze zmiennych środowiskowych
  db.py          klient MongoDB i inicjalizacja Beanie
  main.py        endpointy FastAPI i obsługa błędów
  models.py      dokumenty BrokenUser i User
  monitoring.py  listener logujący komendy zapisu
  rules.py       reguła blokady konta
  service.py     read-modify-write z ponowieniami i bez zabezpieczeń
demo.py          scenariusz wyścigu z asercjami
TEORIA.md        opis problemu
```
