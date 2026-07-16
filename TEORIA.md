## 1. Przykładowy scenariusz

Wyobraź sobie mechanizm blokady konta po nieudanych logowaniach: pięć nieudanych prób w oknie piętnastu minut zakłada blokadę, a każda kolejna próba wydłuża jej czas. Mechanizm przeszedł code review, audyt bezpieczeństwa, jest napisany poprawnie.

I mimo to na produkcji pojawił się problem... Nie dlatego, że ktoś źle zaimplementował kod. Nie dlatego, że ktoś zapomniał o jakimś przypadku brzegowym.

Zadziała poprawnie za każdym razem, gdy uruchomisz ją sam. Przestanie działać dopiero wtedy, gdy w tej samej sekundzie zdarzy się coś zupełnie z nią niezwiązanego.

## 2. Dwa procesy, które nic o sobie nie wiedzą

Wyobraź sobie scenariusz, w którym równolegle dzieją się dwie rzeczy:

a. Pierwsza to worker uwierzytelniania. Po odrzuconym haśle rejestruje nieudaną próbę i decyduje, czy zablokować konto. To on pilnuje reguły opisanej powyżej.

b. Druga to endpoint API, który zmienia nazwę wyświetlaną użytkownika. O blokadach nie wie nic. Nie czyta pól związanych z logowaniem, nie zna reguły, nie ma z nią żadnego związku. Napisał go inny zespół, w innym sprincie, w zupełnie innym celu.

Te dwa procesy nie mają ze sobą nic wspólnego poza jednym faktem: pracują na tym samym dokumencie / obiekcie / encji użytkownika w bazie.

Nie potrzeba tu żadnego wymyślnego scenariusza. Wystarczy zbieg okoliczności, który zdarza się codziennie. Użytkownik jest zalogowany na telefonie i poprawia swoją nazwę wyświetlaną, bo nie podoba mu się skrót. W tym samym czasie ktoś obcy zgaduje jego hasło z innego adresu IP. Konto ma za sobą cztery nieudane próby. Piąta, ta która ma założyć blokadę, właśnie nadchodzi.

Zwróć uwagę, że użytkownik nie robi nic podejrzanego. Nie próbuje niczego obejść. Zmienia nazwę wyświetlaną i to wszystko.

## 3. Co dzieje się w bazie?

Prześledź, co dzieje się w bazie. Kolejność zdarzeń jest tu bardzo ważna.

| Czas | Worker uwierzytelniania | API profilu | Stan w bazie |
|------|-------------------------|-------------|--------------|
| T0 | odczytuje użytkownika z bazy | | 4 nieudane próby, brak blokady, nazwa "Krzysiek" |
| T1 | | odczytuje tego samego użytkownika | bez zmian |
| T2 | liczy regułę: piąta próba, zakładam blokadę na minutę | | bez zmian |
| T3 | | zmienia nazwę na "Krzysztof" | bez zmian |
| T4 | zapisuje | | **5 prób, blokada aktywna**, nazwa "Krzysiek" |
| T5 | | zapisuje | **4 próby, brak blokady**, nazwa "Krzysztof" |

W T4 blokada powstaje. Reguła zadziałała dokładnie tak, jak została napisana. W T5 blokada znika. Licznik wraca do czterech.

## 4. Dlaczego blokada zniknęła?

API profilu nigdy nie odwoływało się do licznika prób ani do pola blokady. Nie czytało ich, nie zmieniało, nie wiedziało o ich istnieniu. A mimo to skasowało decyzję, którą worker podjął sekundę wcześniej.

Powód jest prosty i dlatego łatwo go przeoczyć. API profilu odczytało użytkownika w T1 i od tej chwili trzymało w pamięci zdjęcie stanu z tamtego momentu. W T5 odesłało to zdjęcie z powrotem do bazy razem ze swoją jedną poprawką. Wszystko, co wydarzyło się pomiędzy, zostało zastąpione wartościami sprzed odczytu.

To jest **lost update**. Zapis oparty na nieaktualnym odczycie, wykonany bez sprawdzenia, czy odczyt jest jeszcze aktualny.

## 5. Nikt się o tym nie dowie

W tej sytuacji nie dowiesz się o błędzie! Nie było wyjątku. Nie było nieudanego zapisu. Nie było błędu w logu. Oba zapisy do bazy wykonały się poprawnie i oba zwróciły potwierdzenie. Oba requesty HTTP dostały status dwieście. Użytkownik zobaczył swoją nową nazwę i był zadowolony.

Baza danych nie zrobiła nic złego. Wykonała dokładnie to polecenie, które dostała. Aplikacja poprosiła o zapisanie konkretnego stanu i baza go zapisała.

Nikt się nie dowie, że blokada zniknęła. Monitoring nic nie pokaże, bo nic się nie zepsuło. Testy dalej przechodzą, bo w teście reguła jest uruchamiana sama. Atakujący dostaje kolejne próby, a mechanizm, który miał go zatrzymać, po prostu przestał istnieć.

## 6. Czy to popularny problem?

Trzy rzeczy, które warto zauważyć:

**Wystarczająco szerokie okno czasowe.** Między odczytem a zapisem mija zwykle kilkadziesiąt milisekund. To wystarczy, żeby drugi proces zdążył zrobić wszystko.

**Duży ruch.** Przy równoległych requestach z API, workerze i procesie w tle nakładanie się odczytów na tym samym dokumencie nie jest przypadkiem, tylko normą.

**To nie jest kwestia bazy.** Ten sam mechanizm działa w bazie SQL, gdy warstwa dostępu do danych generuje aktualizację wszystkich kolumn na podstawie obiektu z pamięci.

## 7. Co działa źle?

Zapis z T5 zrobił dwie osobne rzeczy źle. Warto je rozdzielić, bo mają dwie różne odpowiedzi i rozwiązują dwa różne przypadki.

**Był za szeroki.** API zmieniło jedno pole, a wysłało do bazy wszystkie. Razem z nazwą odesłało licznik prób i pole blokady, których nawet nie tknęło. Odpowiedzią jest zawężenie zapisu do faktycznie zmienionych pól.

**Był bezwarunkowy.** Baza dostała polecenie "ustaw te wartości" i nie miała jak sprawdzić, czy opierają się na aktualnym odczycie. Odpowiedzią jest dołożenie do zapisu warunku, który baza może odrzucić.

Pierwsza wada odpowiada za to, co widać w tabeli: zniknęła blokada, której API w ogóle nie dotykało. To jest **szkoda poboczna**, czyli zniszczenie pól spoza zainteresowań procesu. Druga wada jest głębsza i dotyczy pól, które oba procesy naprawdę zmieniają. Zawężenie zapisu jej nie usuwa.

W projekcie zaimplementowane są odpowiednie mechanizmy, które sobie z tym poradzą.

## 8. Zawężenie zapisu, czyli diff

`use_state_management = True` sprawia, że Beanie zapamiętuje stan odczytany z bazy. Metoda `save_changes()` porównuje go ze stanem w pamięci i wysyła `$set` zawierający **tylko te pola, które faktycznie się zmieniły**. Dokument w pamięci przestaje być ładunkiem zapisu, a staje się źródłem diffa.

Ten sam scenariusz co w sekcji 3, ale z samym diffem, bez żadnego warunku:

| Czas | Worker uwierzytelniania | API profilu | Stan w bazie |
|------|-------------------------|-------------|--------------|
| T4 | `$set` na `failed_attempts`, `last_failed_at`, `locked_until` | | **5 prób, blokada aktywna**, "Krzysiek" |
| T5 | | `$set` na `display_name` | **5 prób, blokada aktywna**, "Krzysztof" |

Oba zapisy przechodzą i oba przeżywają. Zbiory pól są rozłączne, więc nie ma o co się bić. Warto to powiedzieć wprost, bo jest to wniosek niewygodny: **w scenariuszu z sekcji 3 sam diff wystarczy, żeby błąd zniknął.** Blokada zostaje, nazwa się zmienia, nikt nikomu nic nie kasuje.

### Gdzie diff przestaje wystarczać?

Zmień scenariusz tak, żeby oba procesy dotykały tego samego pola. Dwie nieudane próby logowania w tej samej chwili, na przykład atak z dwóch adresów IP naraz. Konto ma tym razem za sobą dwie próby, czyli jest daleko od progu blokady:

| Czas | Worker A | Worker B | Stan w bazie |
|------|----------|----------|--------------|
| T0 | odczytuje: `failed_attempts=2` | | 2 próby |
| T1 | | odczytuje: `failed_attempts=2` | bez zmian |
| T2 | liczy regułę: 2 + 1 = 3 | | bez zmian |
| T3 | | liczy regułę: 2 + 1 = 3 | bez zmian |
| T4 | `$set` na `failed_attempts=3`, `last_failed_at` | | **3 próby** |
| T5 | | `$set` na `failed_attempts=3`, `last_failed_at` | **3 próby** |

Były dwie próby, licznik pokazuje trzy zamiast czterech. Diff nie pomógł w niczym, bo oba procesy wysłały dokładnie te pola, które chciały zmienić. Zapis był wąski i mimo to zgubił dane, bo nowa wartość została policzona ze starej, a stara zdążyła się zdezaktualizować.

Zwróć uwagę, dlaczego licznik startuje tu z dwóch, a nie z czterech jak w sekcji 3. Reguła ma wczesny return przy koncie już zablokowanym, więc gdyby piąta próba założyła blokadę, druga próba nie doliczyłaby się nawet przy wykonaniu sekwencyjnym. Poprawnym wynikiem byłoby wtedy pięć i nie byłoby czego gubić. Lost update na liczniku widać dopiero poniżej progu, gdzie każda próba faktycznie ma się doliczyć.

Wniosek jest taki:

> Diff usuwa szkody poboczne, czyli niszczenie pól, których proces nie dotykał. Nie usuwa lost update na polu, które proces faktycznie zmienia. Diff zawęża stratę, nie wykrywa konfliktu.

Dlatego to nie jest rozwiązanie, tylko połowa rozwiązania. Brakuje wciąż tego samego: **pytania, czy odczyt jest jeszcze aktualny.**

## 9. Optimistic locking

Zwróć uwagę, czego w obu scenariuszach zabrakło. Nie zabrakło blokady, nie zabrakło transakcji, nie zabrakło walidacji. Zabrakło jednego pytania, którego zapisujący nigdy nie zadał: **"czy to, co przeczytałem, jest jeszcze prawdą w momencie zapisu?"**. Zapis wykonał się bez tego pytania i dlatego przeszedł.

Optimistic locking wymusza zadanie tego pytania i to zadanie go w jedynym miejscu, w którym odpowiedź ma sens, czyli w bazie, w tej samej operacji co zapis.

### Zasada

Dokument dostaje dodatkowe pole z rewizją. Obowiązują dwie reguły i nie ma od nich wyjątków:

1. Każdy odczyt zabiera ze sobą rewizję.
2. Każdy zapis podaje rewizję z odczytu jako **warunek** i ustawia nową.

Jeśli w międzyczasie ktokolwiek zapisał ten dokument, rewizja w bazie jest już inna, warunek nie pasuje i zapis nie modyfikuje niczego. Baza nie zgaduje intencji i nie próbuje ratować sytuacji. Po prostu nie robi nic, a aplikacja dostaje informację, że jej odczyt jest nieaktualny.

Nazwa bierze się z założenia, że konflikty są rzadkie. Nie blokujemy nikogo z góry "na wszelki wypadek", tylko pozwalamy wszystkim pracować równolegle i wykrywamy kolizję dopiero w momencie zapisu. Optymizm dotyczy częstotliwości konfliktów, nie ich konsekwencji, bo te są wykrywane w stu procentach przypadków.

Kluczowa różnica wobec diffa: rewizja nie patrzy na pola. Nie interesuje jej, co się zmieniło ani czy zbiory pól się przecinają. Sprawdza tylko, czy dokument jest ten sam, co w chwili odczytu.

### Model

W Beanie wystarczą dwie flagi w klasie `Settings`:

```python
class User(Document):
    """Model docelowy. Diff plus blokada optymistyczna."""

    email: str
    display_name: str
    failed_attempts: int = 0
    last_failed_at: datetime | None = None
    locked_until: datetime | None = None

    class Settings:
        name = "users"

        # zapamiętuje stan odczytany z bazy, dzięki temu save_changes() wysyła sam $set
        use_state_management = True

        # dokłada revision_id do dokumentu i do filtra każdego zapisu
        use_revision = True
```

Te dwie flagi robią dwie różne rzeczy i każda odpowiada za jedną z dwóch wad z sekcji 7. `use_state_management` zawęża **ładunek** zapisu do zmienionych pól. `use_revision` dokłada `revision_id` do **filtra** zapisu, czyli zamienia zapis bezwarunkowy w warunkowy. Pierwsza flaga ogranicza zasięg szkód, druga wykrywa nieaktualny odczyt. Żadna nie zastępuje drugiej.

Dla porównania model, na którym powstał opisany błąd. Różnica to brak obu flag i `.save()` zamiast `save_changes()`:

```python
class BrokenUser(Document):
    """Model bez żadnych zabezpieczeń. Służy tylko do pokazania problemu."""

    email: str
    display_name: str
    failed_attempts: int = 0
    last_failed_at: datetime | None = None
    locked_until: datetime | None = None

    class Settings:
        name = "broken_users"
```

### Scenariusz z sekcji 3, tym razem z rewizją

`revision_id` to UUID, nie licznik, więc poniżej skracam go do czterech znaków.

| Czas | Worker uwierzytelniania | API profilu | Stan w bazie |
|------|-------------------------|-------------|--------------|
| T0 | odczytuje użytkownika, zapamiętuje `revision_id=a1b2` | | 4 próby, brak blokady, "Krzysiek", `a1b2` |
| T1 | | odczytuje tego samego użytkownika, zapamiętuje `revision_id=a1b2` | bez zmian |
| T2 | liczy regułę: piąta próba, zakładam blokadę | | bez zmian |
| T3 | | zmienia nazwę na "Krzysztof" | bez zmian |
| T4 | `save_changes()` z filtrem `revision_id=a1b2` → **pasuje** | | **5 prób, blokada aktywna**, "Krzysiek", `9f3c` |
| T5 | | `save_changes()` z filtrem `revision_id=a1b2` → **nie pasuje**, `RevisionIdWasChanged` | bez zmian, wciąż `9f3c` |
| T6 | | retry: odczytuje ponownie, nakłada zmianę na świeży stan, zapisuje z `9f3c` | **5 prób, blokada aktywna**, "Krzysztof", `c7d1` |

W T5 zapis nie przechodzi. Nie dlatego, że API profilu zrozumiało regułę blokady, bo nadal o niej nic nie wie. Odbija się od niej, bo pracowało na stanie, którego już nie ma. To jest cała idea: **nie musisz wiedzieć, co się zmieniło, żeby wykryć, że coś się zmieniło.**

W T6 obie zmiany są w bazie. Blokada została, nazwa też.

Zwróć uwagę, że tu rewizja wykrywa konflikt, którego sam diff by uniknął, bo pola były rozłączne. Efekt końcowy jest ten sam, koszt to jeden dodatkowy odczyt i zapis. To nie jest wada mechanizmu, tylko cena jego ogólności. Wracam do tego w sekcji o kosztach.

### Scenariusz z dwoma workerami, tym razem z rewizją

Tu rewizja robi to, czego diff nie potrafi:

| Czas | Worker A | Worker B | Stan w bazie |
|------|----------|----------|--------------|
| T0 | odczytuje: `2 próby`, `a1b2` | | 2 próby, `a1b2` |
| T1 | | odczytuje: `2 próby`, `a1b2` | bez zmian |
| T4 | `$set failed_attempts=3` z filtrem `a1b2` → **pasuje** | | **3 próby**, `9f3c` |
| T5 | | `$set failed_attempts=3` z filtrem `a1b2` → **nie pasuje** | bez zmian, `9f3c` |
| T6 | | retry: odczytuje `3 próby`, liczy 3 + 1 = 4, zapisuje z `9f3c` | **4 próby**, `c7d1` |

Dopiero teraz licznik zgadza się z rzeczywistością. Cztery próby, cztery w bazie. Reguła policzyła się dwa razy, za drugim razem na świeżych danych. To jest przypadek, dla którego sam diff nie ma odpowiedzi, a rewizja ma.

### Zapis z ponowieniem

Wykrycie konfliktu to połowa roboty. Druga połowa to decyzja, co dalej. Domyślną odpowiedzią jest ponowienie operacji na świeżym stanie:

```python
async def update_with_retry(
    user_id: PydanticObjectId,
    mutate: Mutation,
    attempts: int = 3,
) -> User:
    """Read-modify-write z detekcją konfliktu.
        Każda próba zaczyna się od świeżego odczytu, więc mutate() dostaje aktualne
        dane i aktualne revision_id. Gdy ktoś zapisał w międzyczasie, save_changes()
        rzuca RevisionIdWasChanged i próbujemy jeszcze raz."""

    for attempt in range(attempts):
        user = await User.get(user_id)
        if user is None:
            raise ValueError("User not found")

        await mutate(user)

        try:
            await user.save_changes()
            return user
        except RevisionIdWasChanged:
            if attempt == attempts - 1:
                logger.warning("Conflict on user %s, no attempts left", user_id)
                raise
            logger.info("Conflict on user %s, retrying (attempt %s)", user_id, attempt + 1)
            # krótki backoff, żeby przy konflikcie nie odpytywać bazy w ciasnej pętli
            await asyncio.sleep(0.05 * (2**attempt))

    raise RuntimeError("unreachable")
```

Kluczowy szczegół siedzi w kształcie tej funkcji. Odczyt jest **wewnątrz pętli**, a logika biznesowa wjeżdża jako `mutate`. Dzięki temu każda próba startuje od nowa: świeży dokument, świeże `revision_id`, reguła przeliczona na aktualnych danych. Gdyby odczyt był przed pętlą, retry odsyłałby ten sam nieaktualny stan z podbitą rewizją, czyli odtwarzałby dokładnie ten błąd, który naprawiamy.

To także miejsce, w którym widać, dlaczego retry musi wołać `mutate` ponownie, zamiast po prostu powtórzyć zapis. W scenariuszu z dwoma workerami powtórzenie samego `$set failed_attempts=5` dałoby ten sam zły wynik. Poprawny wynik daje dopiero ponowne przeliczenie reguły na świeżych danych.

### Gdy ponowienia się skończą

Retry nie zawsze wystarczy. Jeśli konflikt utrzymuje się mimo trzech prób, decyzję trzeba oddać klientowi, zamiast po cichu nadpisać cudze dane. W HTTP to `409 Conflict`:

```python
@app.exception_handler(RevisionIdWasChanged)
async def conflict_handler(_req: Request, _exc: RevisionIdWasChanged) -> JSONResponse:
    """Ponowienia się skończyły, a konflikt dalej występuje. To jest moment,
    w którym decyzję oddajemy klientowi, zamiast po cichu nadpisać cudze dane."""
    return JSONResponse(
        status_code=status.HTTP_409_CONFLICT,
        content={"detail": "Dokument zmienił się w trakcie zapisu, spróbuj ponownie."},
    )
```

Warto zauważyć, jak zmienia się charakter systemu. Cichy lost update zamienia się w jawny kod odpowiedzi, który widać w logach i na dashboardzie. Wcześniej nikt się nie dowiedział. Teraz dowiaduje się każdy.
