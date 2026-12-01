from datetime import datetime
from typing import Literal
import uuid

from pydantic import BaseModel, ConfigDict


class LockStatusResponse(BaseModel):
    device_online: bool
    door_state: Literal["locked", "unlocked"]
    last_updated: datetime


class UnlockLogPublic(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: uuid.UUID | None
    username: str | None
    event_type: Literal["REMOTE_OPEN", "UNLOCK_OK", "UNLOCK_FAIL"]
    source: Literal["WEB", "HARDWARE"]
    success: bool
    created_at: datetime


class RemoteUnlockResponse(BaseModel):
    detail: str
    command_published: bool
    device_online: bool
    door_state: Literal["locked", "unlocked"]
    log: UnlockLogPublic
