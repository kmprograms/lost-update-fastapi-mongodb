from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
    """Konfiguracja czytana ze zmiennych środowiskowych i pliku .env."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    mongo_uri: str
    mongo_db_name: str = "race_demo"
    log_mongo_commands: bool = False

    # adres API, pod który uderza demo.py
    api_url: str = "http://127.0.0.1:8000"


@lru_cache
def get_settings() -> Settings:
    """Cache, żeby nie parsować .env przy każdym wywołaniu."""
    return Settings()  # type: ignore[call-arg]