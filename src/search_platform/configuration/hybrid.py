"""Default-off controls for embedding evaluation and asynchronous product work."""

from urllib.parse import urlsplit

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class HybridSettings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore", hide_input_in_errors=True)

    search_hybrid_enabled: bool = False
    search_hybrid_embedding_url: str | None = Field(default=None, max_length=2048)
    search_hybrid_embedding_timeout_seconds: float = Field(default=5, gt=0, le=30)
    search_hybrid_embedding_batch_size: int = Field(default=16, ge=1, le=64)
    search_hybrid_embedding_response_bytes: int = Field(default=4194304, ge=1024, le=8388608)
    search_hybrid_worker_enabled: bool = False
    search_hybrid_worker_batch_size: int = Field(default=32, ge=1, le=64)
    search_hybrid_worker_lease_seconds: int = Field(default=60, ge=1, le=300)
    search_hybrid_worker_retry_limit: int = Field(default=5, ge=1, le=20)
    search_hybrid_worker_poll_seconds: float = Field(default=1, ge=0.1, le=30)
    search_hybrid_vector_enabled: bool = False
    search_hybrid_ann_candidates: int = Field(default=150, ge=1, le=1000)
    search_hybrid_ann_timeout_ms: int = Field(default=200, ge=1, le=5000)
    search_hybrid_vector_response_bytes: int = Field(default=1048576, ge=1024, le=8388608)

    @field_validator("search_hybrid_embedding_url")
    @classmethod
    def endpoint(cls, value: str | None) -> str | None:
        if value == "":
            return None
        if value is not None:
            parsed = urlsplit(value)
            if (
                parsed.scheme not in ("http", "https")
                or not parsed.hostname
                or parsed.port == 0
                or parsed.username is not None
                or parsed.password is not None
                or parsed.query
                or parsed.fragment
                or not parsed.path.endswith("/v1/embeddings")
                or any(not 33 <= ord(char) <= 126 for char in value)
            ):
                raise ValueError("Use a trusted HTTP(S) /v1/embeddings URL without credentials")
        return value

    @model_validator(mode="after")
    def enabled_configuration(self) -> "HybridSettings":
        if self.search_hybrid_enabled and self.search_hybrid_embedding_url is None:
            raise ValueError("Enabled hybrid embedding capture requires an embedding URL")
        if self.search_hybrid_worker_enabled and not self.search_hybrid_enabled:
            raise ValueError("The embedding worker requires hybrid search to be enabled")
        if self.search_hybrid_vector_enabled and not self.search_hybrid_enabled:
            raise ValueError("Vector indexing and retrieval require hybrid search to be enabled")
        return self
