[Polski](README.md) | **English**

# Race Conditions in FastAPI + MongoDB

A demonstration of the lost update problem in the read-modify-write pattern and how to fix it with optimistic locking. The project fires two concurrent HTTP requests against the same document and shows the difference between an unconditional write and a conditional write guarded by a document revision.

A full description of the problem, including a timeline of what happens in the database, is in [TEORIA.md](TEORIA.md) (Polish).

## Scenario

A user account has an account lockout mechanism for failed logins. Five failed attempts within a fifteen minute window lock the account, and every further attempt extends the lockout. The rule is implemented correctly in [app/rules.py](app/rules.py).

Two independent processes run concurrently:

- an authentication worker registers the fifth failed attempt and locks the account,
- an API endpoint changes the user's display name and knows nothing about lockouts.

Both read the same document, modify it in memory and write it back. If the write is unconditional, the second one overwrites the whole document with the state from before the lockout decision. The lockout disappears, the counter drops back to four, both requests return 200 and nobody learns that data was lost.

## Two versions of the same code

| | Broken version | Correct version |
|---|---|---|
| Endpoint prefix | `/broken` | none |
| Model | `BrokenUser` | `User` |
| Collection | `broken_users` | `users` |
| Write | `save()`, a `$set` with the full in-memory state | `save_changes()`, a `$set` with the diff only |
| Write filter | `_id` only | `_id` plus `revision_id` |
| Conflict | undetected, silent overwrite | `RevisionIdWasChanged`, retry, then HTTP 409 once retries run out |

The correct version relies on two Beanie settings in [app/models.py](app/models.py). `use_state_management` remembers the state read from the database, so the write sends only the changed fields. `use_revision` adds `revision_id` to the document and to the filter of every write, so a write does not go through if the document changed since it was read.

The retry logic lives in [app/service.py:27](app/service.py#L27). Every attempt starts with a fresh read, so the mutation works on current data. There is an exponential backoff between attempts.

## Requirements

- Python 3.14
- [uv](https://docs.astral.sh/uv/)
- Docker (for MongoDB)

## Running

1. Start the database:

   ```bash
   docker compose up -d
   ```

2. Install dependencies:

   ```bash
   uv sync
   ```

3. Start the API in the first terminal:

   ```bash
   uv run uvicorn app.main:app
   ```

4. Run the demo in the second terminal:

   ```bash
   uv run python demo.py
   ```

The demo creates an account, brings it to four failed attempts and then sends two concurrent requests. It does this twice, once against the broken version and once against the correct one. The assertions in [demo.py](demo.py) verify that the broken version really does drop the counter back to four, and that in the correct version both writes survive.

Expected output:

```
=== CZĘŚĆ A: .save() gubi dane ===
  wynik: display_name='Krzysztof' failed_attempts=4 locked_until=None
  >> Licznik wrócił do 4, blokady nie ma. Atakujący ma kolejne próby.

=== CZĘŚĆ B: revision + save_changes + retry ===
  wynik: display_name='Krzysztof' failed_attempts=5 locked_until=2026-...
  >> Oba zapisy przetrwały. Konto zablokowane, nazwa zmieniona.
```

## Controlling the race window

Every mutating endpoint accepts a `hold_ms` parameter (0 to 5000). It inserts an artificial delay between the read and the write, which widens the window where the interleaving can happen. Without it the race is still possible, but hitting it during manual testing is a matter of luck.

The demo uses `hold_ms=100` for the worker and `hold_ms=300` for the profile, which makes the write order deterministic: the worker writes first, the profile writes second and overwrites its decision.

## Inspecting the commands sent to MongoDB

When `LOG_MONGO_COMMANDS=true`, the listener in [app/monitoring.py](app/monitoring.py) logs every write command. It shows whether the filter contains `revision_id`, how many fields go into `$set` and whether the write matched a document:

```
SAVE | NO GUARD | filter: _id=...a1b2
     | 5 fields | $set: email=..., display_name='Krzysztof', failed_attempts=4, ...

SAVE | REVISION | filter: _id=...c3d4, revision_id=...e5f6
     | 1 fields | $set: display_name='Krzysztof'
     | -> n=0  <-- CONFLICT
```

The `NO GUARD` line with five fields is exactly the mechanism that loses other people's writes. The `REVISION` line with `n=0` is a detected conflict, followed by a retry.

## Endpoints

| Method | Path | Description |
|---|---|---|
| POST | `/users`, `/broken/users` | create an account |
| GET | `/users/{id}`, `/broken/users/{id}` | read an account |
| PATCH | `/users/{id}/profile`, `/broken/users/{id}/profile` | change `display_name` |
| POST | `/users/{id}/failed-login`, `/broken/users/{id}/failed-login` | register a failed login attempt |

Interactive docs: http://127.0.0.1:8000/docs

## Configuration

Environment variables read from the `.env` file by [app/config.py](app/config.py):

| Variable | Default | Description |
|---|---|---|
| `MONGO_URI` | required | MongoDB address |
| `MONGO_DB_NAME` | `race_demo` | database name |
| `LOG_MONGO_COMMANDS` | `false` | log write commands |
| `API_URL` | `http://127.0.0.1:8000` | address that `demo.py` calls |

`API_URL` deliberately uses a numeric address instead of the name `localhost`. The name resolves to two addresses, `127.0.0.1` and `::1`, and an HTTP client following Happy Eyeballs tries IPv6 first. Uvicorn listens on IPv4 only, so the first attempt goes nowhere and the client falls back to IPv4 after roughly 250 ms. That delay spreads the concurrent requests apart and masks the race.

## Project structure

```
app/
  config.py      configuration from environment variables
  db.py          MongoDB client and Beanie initialization
  main.py        FastAPI endpoints and error handling
  models.py      BrokenUser and User documents
  monitoring.py  listener that logs write commands
  rules.py       account lockout rule
  service.py     read-modify-write with retries and without any guard
demo.py          race scenario with assertions
TEORIA.md        problem description (Polish)
```
