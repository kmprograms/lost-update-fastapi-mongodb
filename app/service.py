import asyncio
import logging
from collections.abc import Awaitable, Callable

from beanie import PydanticObjectId
from beanie.exceptions import RevisionIdWasChanged

from app.models import BrokenUser, User

logger = logging.getLogger(__name__)

Mutation = Callable[[User], Awaitable[None]]
BrokenMutation = Callable[[BrokenUser], Awaitable[None]]

async def update_broken(user_id: PydanticObjectId, mutate: BrokenMutation) -> BrokenUser:
    """Wersja bez zabezpieczeń. Read-modify-write, a na końcu .save(),
        czyli $set całym stanem z pamięci. To jest ta wersja, która gubi cudze zapisy."""

    user = await BrokenUser.get(user_id)
    if user is None:
        raise ValueError("User not found")

    await mutate(user)
    await user.save()
    return user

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