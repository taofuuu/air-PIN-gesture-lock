from datetime import datetime
from typing import Literal
import uuid

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.services.security import validate_gesture_sequence


class UserDetail(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    username: str
    role: Literal["user", "admin"]
    created_at: datetime
    updated_at: datetime


class UpdateProfileRequest(BaseModel):
    current_gesture_sequence: list[int]
    new_username: str | None = Field(default=None, min_length=1, max_length=64)
    new_gesture_sequence: list[int] | None = None

    @field_validator("current_gesture_sequence")
    @classmethod
    def _validate_current_gestures(cls, value: list[int]) -> list[int]:
        return validate_gesture_sequence(value)

    @field_validator("new_username")
    @classmethod
    def _strip_new_username(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Username cannot be blank")
        return cleaned

    @field_validator("new_gesture_sequence")
    @classmethod
    def _validate_new_gestures(cls, value: list[int] | None) -> list[int] | None:
        if value is None:
            return None
        return validate_gesture_sequence(value)

    @model_validator(mode="after")
    def _require_at_least_one_change(self) -> "UpdateProfileRequest":
        if self.new_username is None and self.new_gesture_sequence is None:
            raise ValueError("Provide new_username and/or new_gesture_sequence to update")
        return self


class DeleteAccountResponse(BaseModel):
    detail: str
    deleted_user_id: uuid.UUID
