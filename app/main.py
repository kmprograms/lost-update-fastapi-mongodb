import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime

from beanie import PydanticObjectId
from beanie.exceptions import RevisionIdWasChanged
from fastapi import FastAPI, Query, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app.db import mongo_client
from app.models import BrokenUser, User
from app.rules import register_failed_login
from app.service import update_broken, update_with_retry

@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s.%(msecs)03d | %(message)s",
        datefmt="%H:%M:%S",
        force=True,
    )
    async with mongo_client():
        yield

app = FastAPI(title="Race Conditions Demo", lifespan=lifespan)

class UserCreate(BaseModel):
    email: str
    display_name: str


class UserRead(BaseModel):
    id: PydanticObjectId
    email: str
    display_name: str
    failed_attempts: int
    last_failed_at: datetime | None
    locked_until: datetime | None

HoldMs = Query(0, ge=0, le=5_000, description="Sztuczne okno między odczytem a zapisem (ms).")

async def hold(hold_ms: int) -> None:
    if hold_ms:
        await asyncio.sleep(hold_ms / 1000)

# --- wersja bez zabezpieczeń --------------------------------------------------

@app.post("/broken/users", response_model=UserRead, status_code=status.HTTP_201_CREATED)
async def create_broken_user(payload: UserCreate) -> BrokenUser:
    user = BrokenUser(email=payload.email, display_name=payload.display_name)
    await user.insert()
    return user

@app.get("/broken/users/{user_id}", response_model=UserRead)
async def get_broken_user(user_id: PydanticObjectId) -> BrokenUser:
    user = await BrokenUser.get(user_id)
    if user is None:
        raise ValueError("User not found")
    return user

@app.patch("/broken/users/{user_id}/profile", response_model=UserRead)
async def update_broken_profile(
    user_id: PydanticObjectId,
    display_name: str,
    hold_ms: int = HoldMs,
) -> BrokenUser:
    async def mutate(user: BrokenUser) -> None:
        user.display_name = display_name
        await hold(hold_ms)

    return await update_broken(user_id, mutate)


@app.post("/broken/users/{user_id}/failed-login", response_model=UserRead)
async def broken_failed_login(user_id: PydanticObjectId, hold_ms: int = HoldMs) -> BrokenUser:
    async def mutate(user: BrokenUser) -> None:
        register_failed_login(user, datetime.now(UTC))
        await hold(hold_ms)

    return await update_broken(user_id, mutate)


# --- wersja z blokadą optymistyczną -------------------------------------------

@app.post("/users", response_model=UserRead, status_code=status.HTTP_201_CREATED)
async def create_user(payload: UserCreate) -> User:
    user = User(email=payload.email, display_name=payload.display_name)
    await user.insert()
    return user

@app.get("/users/{user_id}", response_model=UserRead)
async def get_user(user_id: PydanticObjectId) -> User:
    user = await User.get(user_id)
    if user is None:
        raise ValueError("User not found")
    return user

@app.patch("/users/{user_id}/profile", response_model=UserRead)
async def update_profile(
    user_id: PydanticObjectId,
    display_name: str,
    hold_ms: int = HoldMs,
) -> User:
    async def mutate(user: User) -> None:
        user.display_name = display_name
        await hold(hold_ms)

    return await update_with_retry(user_id, mutate)

@app.post("/users/{user_id}/failed-login", response_model=UserRead)
async def failed_login(user_id: PydanticObjectId, hold_ms: int = HoldMs) -> User:
    """Wywoływane przez serwis uwierzytelniania po odrzuconym haśle."""

    async def mutate(user: User) -> None:
        register_failed_login(user, datetime.now(UTC))
        await hold(hold_ms)

    return await update_with_retry(user_id, mutate)


# --- błędy --------------------------------------------------------------------


@app.exception_handler(ValueError)
async def not_found_handler(_req: Request, exc: ValueError) -> JSONResponse:
    return JSONResponse(status_code=status.HTTP_404_NOT_FOUND, content={"detail": str(exc)})


@app.exception_handler(RevisionIdWasChanged)
async def conflict_handler(_req: Request, _exc: RevisionIdWasChanged) -> JSONResponse:
    """Ponowienia się skończyły, a konflikt dalej występuje. To jest moment,
    w którym decyzję oddajemy klientowi, zamiast po cichu nadpisać cudze dane."""
    return JSONResponse(
        status_code=status.HTTP_409_CONFLICT,
        content={"detail": "Dokument zmienił się w trakcie zapisu, spróbuj ponownie."},
    )