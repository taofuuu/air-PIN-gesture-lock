from datetime import datetime
from typing import Literal
import uuid

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.services.security import validate_gesture_sequence


class UserPublic(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    username: str
    role: Literal["user", "admin"]
    created_at: datetime


class RegisterRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=64)
    gesture_sequence: list[int]
    role: Literal["user", "admin"] = "user"

    @field_validator("username")
    @classmethod
    def _strip_username(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Username cannot be blank")
        return cleaned

    @field_validator("gesture_sequence")
    @classmethod
    def _validate_gestures(cls, value: list[int]) -> list[int]:
        return validate_gesture_sequence(value)


class LoginRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=64)
    gesture_sequence: list[int]

    @field_validator("username")
    @classmethod
    def _strip_username(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Username cannot be blank")
        return cleaned

    @field_validator("gesture_sequence")
    @classmethod
    def _validate_gestures(cls, value: list[int]) -> list[int]:
        return validate_gesture_sequence(value)


class LoginResponse(BaseModel):
    token_id: uuid.UUID
    token_type: Literal["bearer"] = "bearer"
    expires_at: datetime
    user: UserPublic


class SessionInfoResponse(BaseModel):
    token_id: uuid.UUID
    expires_at: datetime
    user: UserPublic


class LogoutResponse(BaseModel):
    detail: str
