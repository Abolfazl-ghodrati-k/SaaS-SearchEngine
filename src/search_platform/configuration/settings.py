from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore")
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

    worker_poll_seconds: float = Field(default=1.0, ge=0.1, le=10)
    worker_lease_seconds: int = Field(default=30, ge=1, le=300)
    worker_retry_base_seconds: int = Field(default=2, ge=1, le=60)
    worker_retry_max_seconds: int = Field(default=60, ge=1, le=3600)
