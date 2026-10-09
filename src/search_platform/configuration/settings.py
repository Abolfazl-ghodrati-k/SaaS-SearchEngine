from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore", hide_input_in_errors=True)
    api_role: Literal["all", "search", "ingestion", "control"] = "all"
    database_pool_size: int = Field(default=5, ge=1, le=10)
    telemetry_token: SecretStr | None = Field(default=None, min_length=32)
    telemetry_endpoint: str | None = Field(default=None, max_length=2048)
    telemetry_export_token: SecretStr | None = Field(default=None, min_length=32)

    @field_validator("telemetry_export_token")
    @classmethod
    def export_header(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None and (
            len(value.get_secret_value()) > 4096
            or any(not 33 <= ord(c) <= 126 for c in value.get_secret_value())
        ):
            raise ValueError("Export token must be bounded visible ASCII without whitespace")
        return value

    telemetry_sample_ratio: float = Field(default=0.1, ge=0, le=1)

    @field_validator("telemetry_endpoint")
    @classmethod
    def trace_endpoint(cls, value: str | None) -> str | None:
        if value is not None:
            parsed = urlsplit(value)
            if parsed.port == 0:
                raise ValueError("Collector endpoint port must be nonzero")
            if any(not 33 <= ord(c) <= 126 for c in value):
                raise ValueError("Collector endpoint must be visible ASCII without whitespace")
            if (
                parsed.scheme not in ("http", "https")
                or not parsed.hostname
                or parsed.username
                or parsed.password
                or parsed.query
                or parsed.fragment
                or parsed.path != "/v1/traces"
            ):
                raise ValueError(
                    "A collector HTTP(S) /v1/traces endpoint without embedded credentials is required"
                )
        return value

    search_cursor_limit: int = Field(default=16, ge=1, le=128)
    database_url: SecretStr
    auth_signing_key: SecretStr = Field(min_length=32)
    auth_issuer: str = "search-local-issuer"
    auth_audience: str = "search-canonical-api"
    opensearch_url: str = "https://opensearch:9200"
    opensearch_username: str = "admin"
    opensearch_password: SecretStr | None = None
    opensearch_verify_certs: bool = True
    object_storage_endpoint: str = "http://object-storage:9000"
    object_storage_bucket: str = "search-artifacts"
    object_storage_directory: str = "/tmp/search-platform-objects"

    worker_poll_seconds: float = Field(default=1.0, ge=0.1, le=10)
    worker_lease_seconds: int = Field(default=30, ge=1, le=300)
    worker_retry_base_seconds: int = Field(default=2, ge=1, le=60)
    worker_retry_max_seconds: int = Field(default=60, ge=1, le=3600)
