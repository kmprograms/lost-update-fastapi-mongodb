import logging
from datetime import datetime
from typing import Any

from bson import ObjectId
from pymongo import monitoring

logger = logging.getLogger("mongo")

def _value(value: Any) -> str:
    if isinstance(value, datetime):
        return value.strftime("%H:%M:%S")
    if isinstance(value, ObjectId):
        return f"...{str(value)[-4:]}"
    if isinstance(value, bytes):
        return f"...{value.hex()[-4:]}"
    return repr(value)

def _document(document: dict) -> str:
    return ", ".join(f"{key}={_value(value)}" for key, value in document.items())

class CommandLogger(monitoring.CommandListener):
    """Loguje komendy zapisu wysyłane przez Beanie."""

    def started(self, event: monitoring.CommandStartedEvent) -> None:
        if event.command_name != "findAndModify":
            return

        query: dict = event.command.get("query", {})
        changes: dict = event.command.get("update", {}).get("$set", {})

        # filtr z revision_id to zapis warunkowy, sam _id to zapis bezwarunkowy
        guard = "REVISION" if "revision_id" in query else "NO GUARD"

        logger.info("SAVE | %s | filter: %s", guard, _document(query))
        logger.info("     | %s fields | $set: %s", len(changes), _document(changes))

    def succeeded(self, event: monitoring.CommandSucceededEvent) -> None:
        if event.command_name != "findAndModify":
            return

        # przy zapisie warunkowym brak dopasowania oznacza wykryty konflikt
        matched = event.reply.get("lastErrorObject", {}).get("n", 0)
        logger.info("     | -> n=%s%s", matched, "  <-- CONFLICT" if matched == 0 else "")

    def failed(self, event: monitoring.CommandFailedEvent) -> None:
        # metoda jest wymagana przez interfejs, bazowa wersja rzuca NotImplementedError
        pass

def register_command_logger() -> None:
    """Rejestruje listener globalnie.
    Musi być wywołane przed utworzeniem klienta, bo listenery są czytane przy jego tworzeniu."""
    monitoring.register(CommandLogger())