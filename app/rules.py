from datetime import datetime, timedelta

from app.models import BrokenUser, User

# po tylu nieudanych próbach w oknie zakładamy blokadę
MAX_ATTEMPTS = 5

# próby starsze niż to nie liczą się do serii
ATTEMPT_WINDOW = timedelta(minutes=15)

# czas blokady rośnie z każdą kolejną nieudaną próbą
LOCKOUT_STEPS: tuple[timedelta, ...] = (
    timedelta(minutes=1),
    timedelta(minutes=5),
    timedelta(minutes=30),
)

def lockout_duration(failed_attempts: int) -> timedelta:
    step = failed_attempts - MAX_ATTEMPTS
    return LOCKOUT_STEPS[min(step, len(LOCKOUT_STEPS) - 1)]

def is_locked(user: BrokenUser | User, now: datetime) -> bool:
    return user.locked_until is not None and user.locked_until > now

def register_failed_login(user: BrokenUser | User, now: datetime) -> None:
    """Rejestruje nieudaną próbę logowania i decyduje o blokadzie konta."""

    # konto już zablokowane, licznika nie ruszamy
    if is_locked(user, now):
        return

    # okno przesuwne: poprzednia próba za stara, seria zaczyna się od nowa
    if user.last_failed_at and now - user.last_failed_at > ATTEMPT_WINDOW:
        user.failed_attempts = 1
    else:
        user.failed_attempts += 1

    user.last_failed_at = now

    if user.failed_attempts >= MAX_ATTEMPTS:
        user.locked_until = now + lockout_duration(user.failed_attempts)