"""Public account and prepaid billing request contracts."""

import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

Password = Annotated[str, Field(strict=True, min_length=12, max_length=128)]
SecretToken = Annotated[str, Field(strict=True, min_length=32, max_length=256)]
IdempotencyKey = Annotated[str, Field(pattern=r"^[A-Za-z0-9._:-]{8,128}$")]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


class EmailInput(Input):
    email: Annotated[str, Field(strict=True, min_length=3, max_length=254)]

    @field_validator("email")
    @classmethod
    def normalized_email(cls, value: str) -> str:
        value = value.strip().lower()
        if not re.fullmatch(r"[a-z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-z0-9-]+(?:\.[a-z0-9-]+)+", value):
            raise ValueError("A valid email address is required")
        return value


class Signup(EmailInput):
    password: Password
    display_name: Annotated[str, Field(strict=True, min_length=1, max_length=128)]


class Login(EmailInput):
    password: Annotated[str, Field(strict=True, min_length=1, max_length=128)]


class TokenInput(Input):
    token: SecretToken


class RefreshInput(Input):
    refresh_token: SecretToken


class ResetPassword(TokenInput):
    password: Password


class ChangePassword(Input):
    current_password: Annotated[str, Field(strict=True, min_length=1, max_length=128)]
    new_password: Password


class AcceptAgreement(Input):
    version: Annotated[str, Field(min_length=1, max_length=64)]
    digest: Annotated[str, Field(pattern=r"^sha256:[0-9a-f]{64}$")]
    legal_name: Annotated[str, Field(strict=True, min_length=1, max_length=256)]
    accepted: Literal[True]


class CreatePayment(Input):
    amount_rial: Annotated[int, Field(strict=True, ge=1000, le=1000000000)]
    idempotency_key: IdempotencyKey


class RefundPayment(Input):
    amount_rial: Annotated[int, Field(strict=True, ge=1, le=1000000000)]
    idempotency_key: IdempotencyKey


class QuoteInput(Input):
    route: Literal[
        "GET /v1/search",
        "POST /v1/search",
        "POST /v2/search",
        "POST /v2/search/facets/more",
        "POST /v2/search/hybrid",
    ]
    request: dict[str, object]
