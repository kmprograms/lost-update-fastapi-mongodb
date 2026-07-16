import asyncio

import httpx

from app.config import get_settings

# nazwa, którą API profilu próbuje zapisać w trakcie wyścigu
NEW_NAME = "Krzysztof"

# worker uwierzytelniania zapisuje jako pierwszy, API profilu jako drugie
WORKER_HOLD_MS = 100
PROFILE_HOLD_MS = 300

async def warm_up(client: httpx.AsyncClient) -> None:
    """Otwiera z góry dwa połączenia HTTP.

        Bez tego drugi request z asyncio.gather() najpierw nawiązuje własne TCP,
        a ten czas wchodzi w okno wyścigu i potrafi je zamknąć. Nawiązanie
        połączenia to koszt infrastruktury, nie element demonstracji."""
    await asyncio.gather(client.get("/docs"), client.get("/docs"))


async def create_user(client: httpx.AsyncClient, prefix: str) -> str:
    """Zakłada konto i doprowadza je do czterech nieudanych prób,
    czyli o jedną od blokady."""
    response = await client.post(
        f"{prefix}/users",
        json={"email": "demo@example.com", "display_name": "Krzysiek"},
    )
    response.raise_for_status()
    user_id: str = response.json()["id"]

    # cztery próby po kolei, bez współbieżności, więc nic się tu nie gubi
    for _ in range(4):
        response = await client.post(f"{prefix}/users/{user_id}/failed-login")
        response.raise_for_status()

    print(f"  konto {user_id}, failed_attempts={response.json()['failed_attempts']}")
    return user_id

async def race(client: httpx.AsyncClient, prefix: str, user_id: str) -> None:
    """Dwa równoległe requesty HTTP do jednego dokumentu.
    Worker rejestruje piątą nieudaną próbę, API profilu zmienia nazwę."""
    worker = client.post(
        f"{prefix}/users/{user_id}/failed-login",
        params={"hold_ms": WORKER_HOLD_MS},
    )
    profile = client.patch(
        f"{prefix}/users/{user_id}/profile",
        params={"display_name": NEW_NAME, "hold_ms": PROFILE_HOLD_MS},
    )

    worker_response, profile_response = await asyncio.gather(worker, profile)
    print(f"  [A] POST  failed-login -> {worker_response.status_code}")
    print(f"  [B] PATCH profile      -> {profile_response.status_code}")

async def show_result(client: httpx.AsyncClient, prefix: str, user_id: str) -> dict:
    response = await client.get(f"{prefix}/users/{user_id}")
    response.raise_for_status()
    user = response.json()
    print(
        f"\n  wynik: display_name={user['display_name']!r} "
        f"failed_attempts={user['failed_attempts']} locked_until={user['locked_until']}"
    )
    return user

async def run_broken(client: httpx.AsyncClient) -> None:
    print("\n=== CZĘŚĆ A: .save() gubi dane ===")
    user_id = await create_user(client, "/broken")
    await race(client, "/broken", user_id)
    user = await show_result(client, "/broken", user_id)

    assert user["display_name"] == NEW_NAME
    assert user["failed_attempts"] == 4, "oczekiwaliśmy utraconej aktualizacji"
    assert user["locked_until"] is None
    print("  >> Licznik wrócił do 4, blokady nie ma. Atakujący ma kolejne próby.")
    print("  >> Oba requesty dostały 200. Nikt się nie dowiedział.\n")

async def run_safe(client: httpx.AsyncClient) -> None:
    print("\n=== CZĘŚĆ B: revision + save_changes + retry ===")
    user_id = await create_user(client, "")
    await race(client, "", user_id)
    user = await show_result(client, "", user_id)

    assert user["display_name"] == NEW_NAME
    assert user["failed_attempts"] == 5, "piąta próba powinna przetrwać"
    assert user["locked_until"] is not None, "konto powinno być zablokowane"
    print("  >> Oba zapisy przetrwały. Konto zablokowane, nazwa zmieniona.\n")


async def main() -> None:
    base_url = get_settings().api_url
    async with httpx.AsyncClient(base_url=base_url, timeout=30) as client:
        try:
            await client.get("/docs")
        except httpx.ConnectError:
            raise SystemExit(
                f"API nie odpowiada pod {base_url}.\n"
                "Uruchom w drugim terminalu: uv run uvicorn app.main:app"
            )

        await warm_up(client)
        await run_broken(client)
        await run_safe(client)


if __name__ == "__main__":
    asyncio.run(main())

"""
->  Wystarczy $inc, po co ta cała rewizja.
    Do zwykłego licznika wystarczy i tam należy go użyć. Nasza reguła nie jest zwykłym licznikiem. Ma 
    wczesny return przy koncie już zablokowanym, ma reset licznika zależny od last_failed_at, i ma czas 
    blokady rosnący z liczbą prób. $inc umie tylko dodać N do starej wartości jednego pola.
    
->  To zrób findAndModify z $inc i returnDocument=after, dostaniesz nowy licznik atomowo.    
    Dostaniesz licznik i to faktycznie rozwiązuje inkrementację. Reset okna przesuwnego i wyliczenie 
    locked_until z eskalacją nadal wymagają drugiego zapisu opartego na odczytanym stanie. Wracasz do 
    read-modify-write, tylko rozbitego na dwie komendy, czyli z większym oknem i gorszą diagnostyką.
    
->  To zrób update z aggregation pipeline, $cond plus $dateDiff.    
    Dla samego licznika da się i będzie to jedna atomowa komenda. Cena to przeniesienie reguły bezpieczeństwa 
    z Pythona do składni Mongo, gdzie nie ma jej jak przetestować. Rewizja jest rozwiązaniem 
    ogólnym dla read-modify-write.
    
->  To wina MongoDB, w SQL tego nie ma.  
    Jest. Każdy ORM generujący UPDATE ... SET wszystkie_kolumny na podstawie obiektu w pamięci ma ten sam 
    problem. Hibernate ma @Version, SQLAlchemy ma version_id_col. To problem wzorca read-modify-write, nie 
    konkretnej bazy.
"""
