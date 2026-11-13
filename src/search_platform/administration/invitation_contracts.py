from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field

from search_platform.accounts.contracts import EmailInput, Input, ResetPassword, TokenInput

AccessLevel = Literal["operator", "finance", "viewer"]


class InviteAdmin(EmailInput):
    display_name: Annotated[str, Field(min_length=1, max_length=128)]
    access_level: AccessLevel


class ChangeAdminAccess(Input):
    admin_id: UUID
    access_level: AccessLevel
    active: bool


__all__ = ["InviteAdmin", "ChangeAdminAccess", "ResetPassword", "TokenInput"]
