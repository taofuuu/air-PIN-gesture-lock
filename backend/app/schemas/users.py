from datetime import datetime
from typing import Literal
import uuid

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.services.security import MIN_ACCOUNT_PASSWORD_LENGTH, validate_account_password


class UserDetail(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    username: str
    role: Literal["user", "admin"]
    created_at: datetime
    updated_at: datetime


class AdminUserDetail(UserDetail):
    enrolled: bool = False
    lock_rebuilt: bool = False


class UpdateProfileRequest(BaseModel):
    current_password: str = Field(..., min_length=1, max_length=256)
    new_username: str | None = Field(default=None, min_length=1, max_length=64)
    new_password: str | None = Field(
        default=None, min_length=MIN_ACCOUNT_PASSWORD_LENGTH, max_length=256
    )

    @field_validator("new_username")
    @classmethod
    def _strip_new_username(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Username cannot be blank")
        return cleaned

    @field_validator("new_password")
    @classmethod
    def _validate_new_password(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return validate_account_password(value)

    @model_validator(mode="after")
    def _require_at_least_one_change(self) -> "UpdateProfileRequest":
        if self.new_username is None and self.new_password is None:
            raise ValueError("Provide new_username and/or new_password to update")
        return self


class UpdateUserRoleRequest(BaseModel):
    role: Literal["user", "admin"]


class DeleteAccountResponse(BaseModel):
    detail: str
    deleted_user_id: uuid.UUID
