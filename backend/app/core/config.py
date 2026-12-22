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
    gemini_api_key: SecretStr = SecretStr("")

    # AI foundation. Models fall back to these defaults when the variables are empty.
    llm_temperature: float = Field(default=0.2, ge=0, le=2)
    llm_max_output_tokens: int = Field(default=1024, ge=16, le=8192)
    ai_timeout_seconds: float = Field(default=30, gt=0, le=300)
    ai_max_retries: int = Field(default=2, ge=0, le=5)  # extra attempts, transient only
    ai_retry_base_delay_seconds: float = Field(default=0.5, ge=0, le=30)
    # The vector column is created with this width (migration 0005); changing it needs a
    # new migration and re-embedding. Gemini embeddings can be truncated to it.
    embedding_dimensions: int = Field(default=768, ge=8, le=2000)
    embedding_batch_size: int = Field(default=32, ge=1, le=100)
    rag_chunk_size: int = Field(default=800, ge=100, le=4000)
    rag_chunk_overlap: int = Field(default=100, ge=0)
    rag_top_k: int = Field(default=4, ge=1, le=20)
    rag_max_top_k: int = Field(default=10, ge=1, le=50)
    rag_min_score: float = Field(default=0.0, ge=-1, le=1)  # cosine similarity floor
    rag_max_chunks_per_document: int = Field(default=150, ge=1)
    ai_max_query_chars: int = Field(default=1000, ge=10, le=20000)
    ai_max_document_bytes: int = Field(default=200_000, ge=1000)
    ai_max_context_chars: int = Field(default=6000, ge=500)  # prompt context budget

    # Agents (Phase 7)
    agent_max_products: int = Field(default=8, ge=1, le=20)  # products per answer
    agent_history_messages: int = Field(default=12, ge=2, le=50)  # context window
    agent_max_thread_messages: int = Field(default=200, ge=10)  # per conversation
    agent_recursion_limit: int = Field(default=12, ge=3, le=50)  # graph step cap
    agent_lock_timeout_seconds: int = Field(default=5, ge=1, le=60)  # busy thread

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
    def _chunk_overlap_smaller_than_size(self) -> Self:
        if self.rag_chunk_overlap >= self.rag_chunk_size:
            raise ValueError("RAG_CHUNK_OVERLAP must be smaller than RAG_CHUNK_SIZE")
        if self.rag_top_k > self.rag_max_top_k:
            raise ValueError("RAG_TOP_K must not exceed RAG_MAX_TOP_K")
        return self

    @model_validator(mode="after")
    def _samesite_none_requires_secure(self) -> Self:
        if self.cookie_samesite == "none" and not self.cookie_secure:
            raise ValueError("COOKIE_SAMESITE=none requires COOKIE_SECURE=true")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]  # database_url comes from the environment
