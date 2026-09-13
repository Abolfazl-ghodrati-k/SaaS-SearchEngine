from pydantic import BaseModel, ConfigDict, Field


class TenantContext(BaseModel):
    """Internal context supplied by credential verification, never a client tenant header."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    tenant_id: str = Field(min_length=1, max_length=128)
    source_id: str = Field(min_length=1, max_length=128)
