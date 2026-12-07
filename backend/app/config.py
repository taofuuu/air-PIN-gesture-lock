from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=BACKEND_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = "postgresql://airpin:airpin@localhost:5432/airpin_db"

    mqtt_enabled: bool = True
    mqtt_host: str = "localhost"
    mqtt_port: int = 1883
    mqtt_username: str = ""
    mqtt_password: str = ""
    mqtt_use_tls: bool = False
    mqtt_topic_events: str = "wand/events"
    mqtt_topic_cmd: str = "wand/cmd"
    mqtt_topic_status: str = "wand/status"
    mqtt_topic_retired: str = "wand/retired"

    # SHA-256 hex of the lock's device token (ADR 0011); empty accepts no device.
    device_token_sha256: str = ""

    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    session_expire_hours: int = 24
    # Keep >= RELAY_OPEN_MS + RELAY_COOLDOWN_MS (firmware/stm32/Core/Inc/relay.h): remote unlock is refused until then.
    door_unlock_duration_seconds: float = 5.0
    enrolment_ttl_seconds: float = 300.0  # five recordings, with resends
    auto_create_tables: bool = True

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def sqlalchemy_database_url(self) -> str:
        """Normalize postgresql:// URLs (e.g. Neon/Supabase) to use psycopg v3."""
        url = self.database_url.strip()
        if url.startswith("postgres://"):
            return "postgresql+psycopg://" + url.removeprefix("postgres://")
        if url.startswith("postgresql://"):
            return "postgresql+psycopg://" + url.removeprefix("postgresql://")
        return url


@lru_cache
def get_settings() -> Settings:
    return Settings()
