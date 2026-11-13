from typing import Annotated
from uuid import UUID

from pydantic import Field

from search_platform.accounts.contracts import EmailInput, Input, Password


class CreateUser(EmailInput):
    display_name: Annotated[str, Field(min_length=1, max_length=128)]
    password: Password


class EditUser(EmailInput):
    display_name: Annotated[str, Field(min_length=1, max_length=128)]
    active: bool


class AdjustWallet(Input):
    operation_id: UUID
    amount_rial: Annotated[int, Field(strict=True, ge=-1000000000, le=1000000000)]
    reason: Annotated[str, Field(min_length=5, max_length=500)]
