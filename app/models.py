from datetime import datetime

from beanie import Document

class BrokenUser(Document):
    """Model bez żadnych zabezpieczeń. Służy tylko do pokazania problemu."""

    email: str
    display_name: str
    failed_attempts: int = 0
    last_failed_at: datetime | None = None
    locked_until: datetime | None = None

    class Settings:
        name = "broken_users"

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