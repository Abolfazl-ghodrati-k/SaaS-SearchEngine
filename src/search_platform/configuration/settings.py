import json
import re
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import SettingsConfigDict

from search_platform.configuration.hybrid_query import QuerySettings


class Settings(QuerySettings):
    model_config = SettingsConfigDict(extra="ignore", hide_input_in_errors=True)
    api_role: Literal["all", "search", "ingestion", "control"] = "all"
    search_hybrid_public_enabled: bool = False
    search_category_ranking_enabled: bool = False
    search_category_ranking_manifest: Path | None = None

    @field_validator("search_category_ranking_manifest", mode="before")
    @classmethod
    def optional_category_manifest(cls, value: str | Path | None) -> str | Path | None:
        return None if value == "" else value

    @model_validator(mode="after")
    def category_ranking_configuration(self) -> "Settings":
        if self.search_category_ranking_enabled and (
            not self.search_indexed_enabled or self.search_category_ranking_manifest is None
        ):
            raise ValueError("Category ranking requires indexed search and a deployment manifest")
        return self

    @model_validator(mode="after")
    def public_hybrid_configuration(self) -> "Settings":
        if self.search_hybrid_public_enabled and not self.search_hybrid_query_enabled:
            raise ValueError("Public hybrid search requires the query switch")
        return self

    database_pool_size: int = Field(default=5, ge=1, le=10)
    performance_diagnostics: bool = False
    search_slow_request_ms: float = Field(default=0, ge=0, le=30000)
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

    measurement_enabled: bool = False
    measurement_signing_keys: SecretStr | None = None
    measurement_active_key_id: str = Field(default="v1", pattern=r"^[A-Za-z0-9_-]{1,32}$")
    measurement_sources: list[str] = Field(default_factory=list, max_length=128)
    measurement_pilot_id: str = Field(
        default="synthetic-pilot", min_length=1, max_length=64, pattern=r"^[A-Za-z0-9._-]+$"
    )
    measurement_variant: str = Field(
        default="baseline", min_length=1, max_length=32, pattern=r"^[A-Za-z0-9._-]+$"
    )
    measurement_retention_days: int = Field(default=7, ge=1, le=30)
    routing_enabled: bool = False
    routing_assignment_key: SecretStr | None = Field(default=None, min_length=32, max_length=512)

    @field_validator("measurement_signing_keys")
    @classmethod
    def measurement_key_ring(cls, value: SecretStr | None) -> SecretStr | None:
        if value is None:
            return None
        raw = value.get_secret_value()
        if len(raw.encode("utf-8")) > 8192:
            raise ValueError("Measurement key ring exceeds its byte limit")
        try:
            keys = json.loads(raw)
        except (ValueError, TypeError) as exc:
            raise ValueError("Measurement keys must be a JSON object") from exc
        if (
            not isinstance(keys, dict)
            or not 1 <= len(keys) <= 4
            or any(
                not isinstance(key, str)
                or re.fullmatch(r"[A-Za-z0-9_-]{1,32}", key) is None
                or not isinstance(secret, str)
                or not 32 <= len(secret.encode("utf-8")) <= 512
                for key, secret in keys.items()
            )
        ):
            raise ValueError("Use one to four named measurement keys of 32 to 512 bytes")
        return value

    @field_validator("measurement_sources")
    @classmethod
    def measurement_source_scopes(cls, values: list[str]) -> list[str]:
        for value in values:
            parts = value.split("/")
            if len(parts) != 2 or any(
                not part
                or len(part) > 128
                or any(ord(char) < 33 or ord(char) == 127 for char in part)
                for part in parts
            ):
                raise ValueError("Measurement sources must use exact tenant/source pairs")
        if len(set(values)) != len(values):
            raise ValueError("Measurement source scopes must be unique")
        return values

    @model_validator(mode="after")
    def measurement_configuration(self) -> "Settings":
        if self.measurement_enabled:
            if self.measurement_signing_keys is None or not self.measurement_sources:
                raise ValueError(
                    "Enabled measurement requires signing keys and pilot source scopes"
                )
            keys = json.loads(self.measurement_signing_keys.get_secret_value())
            if self.measurement_active_key_id not in keys:
                raise ValueError("Active measurement key is absent from the key ring")
        if self.routing_enabled and (
            self.routing_assignment_key is None or not self.measurement_enabled
        ):
            raise ValueError("Enabled routing requires an assignment key and opted-in measurement")
        return self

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

    # Experimental exact path; enable only in explicitly qualified deployments.
    search_indexed_enabled: bool = False
    kafka_enabled: bool = False
    kafka_bootstrap_servers: str = "kafka:9092"
    kafka_catalog_topic: str = "search.catalog.changes.v1"
    kafka_dlq_topic: str = "search.index.dlq.v1"
    kafka_consumer_group: str = "search-projection-v1"
    kafka_batch_size: int = Field(default=16, ge=1, le=100)
    kafka_retry_limit: int = Field(default=10, ge=1, le=100)
    search_scalable_enabled: bool = False
    search_candidate_batch_max: int = Field(default=500, ge=1, le=1000)
    search_verification_batch_size: int = Field(default=100, ge=1, le=100)
    search_cursor_fetch_batch_max: int = Field(default=250, ge=1, le=1000)
    search_candidate_limit: int = Field(default=100000, ge=1001, le=1000000)
    search_memory_bytes: int = Field(default=134217728, ge=16777216, le=268435456)
    search_batch_bytes: int = Field(default=8388608, ge=65536, le=33554432)
    search_spool_bytes: int = Field(default=268435456, ge=2097152, le=1073741824)
    search_snapshot_bytes: int = Field(default=67108864, ge=2097152, le=268435456)
    search_source_snapshot_bytes: int = Field(default=268435456, ge=2097152, le=1073741824)
    search_build_concurrency: int = Field(default=2, ge=1, le=16)
    search_aggregate_bytes: int = Field(default=16777216, ge=65536, le=67108864)
    search_execution_seconds: float = Field(default=30, gt=0, le=30)
    search_cursor_seconds: int = Field(default=120, ge=1, le=3600)
    search_cursor_limit: int = Field(default=16, ge=1, le=128)
    database_url: SecretStr
    auth_signing_key: SecretStr = Field(min_length=32)
    auth_issuer: str = "search-local-issuer"
    auth_audience: str = "search-canonical-api"
    auth_mock_delivery_enabled: bool = False
    mock_payments_enabled: bool = False
    admin_invitation_base_url: str = "http://localhost:3002/set-password"
    admin_invitation_delivery: Literal["link", "smtp"] = "link"
    auth_smtp_host: str | None = None
    auth_smtp_port: int = Field(default=587, ge=1, le=65535)
    auth_smtp_username: str | None = None
    auth_smtp_password: SecretStr | None = None
    auth_smtp_from: str = "accounts@localhost"
    auth_smtp_starttls: bool = True
    opensearch_url: str = "https://opensearch:9200"
    opensearch_username: str = "admin"
    opensearch_password: SecretStr | None = None
    opensearch_verify_certs: bool = True
    object_storage_endpoint: str = "http://object-storage:9000"
    object_storage_bucket: str = "search-artifacts"
    object_storage_directory: str = "/tmp/search-platform-objects"

    worker_poll_seconds: float = Field(default=1.0, ge=0.1, le=10)
    worker_idle_poll_seconds: float = Field(default=1.0, ge=0.1, le=10)
    worker_projection_batch_size: int = Field(default=1, ge=1, le=16)
    worker_fanout_batch_size: int = Field(default=1, ge=1, le=16)
    worker_index_batch_size: int = Field(default=1, ge=1, le=16)
    worker_reconciliation_batch_size: int = Field(default=1, ge=1, le=16)
    worker_reconciliation_scan_seconds: float = Field(default=30, ge=0, le=300)
    worker_lease_seconds: int = Field(default=30, ge=1, le=300)
    worker_retry_base_seconds: int = Field(default=2, ge=1, le=60)
    worker_retry_max_seconds: int = Field(default=60, ge=1, le=3600)
