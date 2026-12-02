from datetime import datetime
from typing import Literal
import uuid

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.users import UserDetail
from app.services.security import MIN_ACCOUNT_PASSWORD_LENGTH, validate_account_password


class UserPublic(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    username: str
    role: Literal["user", "admin"]
    created_at: datetime


class RegisterRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=64)
    password: str = Field(..., min_length=MIN_ACCOUNT_PASSWORD_LENGTH, max_length=256)
    # No role: whoever registers becomes a "user" (see app.routers.auth.register)

    @field_validator("username")
    @classmethod
    def _strip_username(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Username cannot be blank")
        return cleaned

    @field_validator("password")
    @classmethod
    def _validate_password(cls, value: str) -> str:
        return validate_account_password(value)


class LoginRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=64)
    password: str = Field(..., min_length=1, max_length=256)

    @field_validator("username")
    @classmethod
    def _strip_username(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Username cannot be blank")
        return cleaned


class LoginResponse(BaseModel):
    token_id: uuid.UUID
    token_type: Literal["bearer"] = "bearer"
    expires_at: datetime
    user: UserDetail


class SessionInfoResponse(BaseModel):
    token_id: uuid.UUID
    expires_at: datetime
    user: UserDetail


class LogoutResponse(BaseModel):
    detail: str
