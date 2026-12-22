from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Literal, Self

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# backend/app/core/config.py -> repository root is three levels above this package
ROOT_ENV_FILE = Path(__file__).resolve().parents[3] / ".env"
BACKEND_DIR = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=ROOT_ENV_FILE,
        env_file_encoding="utf-8",
        extra="ignore",
        hide_input_in_errors=True,  # never echo secrets in validation errors
    )

    app_name: str = "Catalogue Bidding Marketplace"
    debug: bool = True
    database_url: str
    cors_origins: list[str] = ["http://localhost:5173"]

    llm_provider: str = "gemini"
    llm_model: str = ""
    embedding_provider: str = "gemini"
    embedding_model: str = ""
    gemini_api_key: str = ""

    # HS256 needs a key of at least 32 bytes; there is deliberately no default.
    jwt_secret_key: SecretStr
    jwt_access_token_expire_minutes: int = 30
    cookie_secure: bool = False
    cookie_samesite: Literal["lax", "strict", "none"] = "lax"
    cookie_domain: str | None = None

    # Product image uploads (local filesystem; see docs/architecture.md)
    upload_dir: Path = BACKEND_DIR / "uploads"
    max_upload_bytes: int = 5 * 1024 * 1024
    max_images_per_product: int = 8

    # Auction engine. Money is Decimal (NUMERIC(12,2) in the database), never float.
    auction_min_bid_increment: Decimal = Field(
        default=Decimal("1.00"), gt=0, decimal_places=2
    )
    auction_anti_snipe_window_seconds: int = Field(default=120, ge=0)
    auction_anti_snipe_extension_seconds: int = Field(default=120, gt=0)
    auction_worker_interval_seconds: float = Field(default=5, gt=0)

    @field_validator("jwt_secret_key")
    @classmethod
    def _check_secret_length(cls, value: SecretStr) -> SecretStr:
        if len(value.get_secret_value()) < 32:
            raise ValueError("JWT_SECRET_KEY must be at least 32 characters")
        return value

    @field_validator("cookie_samesite", mode="before")
    @classmethod
    def _lowercase_samesite(cls, value: object) -> object:
        return value.lower() if isinstance(value, str) else value

    @field_validator("cookie_domain", mode="before")
    @classmethod
    def _empty_domain_is_none(cls, value: object) -> object:
        return value or None

    @model_validator(mode="after")
    def _samesite_none_requires_secure(self) -> Self:
        if self.cookie_samesite == "none" and not self.cookie_secure:
            raise ValueError("COOKIE_SAMESITE=none requires COOKIE_SECURE=true")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]  # database_url comes from the environment
