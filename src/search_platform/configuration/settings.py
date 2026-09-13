from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore")
    database_url: SecretStr
    auth_signing_key: SecretStr = Field(min_length=32)
    auth_issuer: str = "search-local-issuer"
    auth_audience: str = "search-canonical-api"
    opensearch_url: str = "http://opensearch:9200"
    object_storage_endpoint: str = "http://object-storage:9000"
    object_storage_bucket: str = "search-artifacts"
