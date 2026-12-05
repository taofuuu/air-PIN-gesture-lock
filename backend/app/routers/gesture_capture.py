from datetime import datetime

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel

from app.dependencies import get_current_session
from app.models import UserSession
from app.services.gesture_capture import GestureCaptureManager

router = APIRouter(prefix="/api", tags=["gesture-capture"])


class GestureCaptureResponse(BaseModel):
    """A wand reservation. Only POST /api/enrolment hands one out; this route releases it."""

    capture_token: str
    expires_in_seconds: float
    expires_at: datetime


class StopCaptureResponse(BaseModel):
    detail: str


@router.delete("/gesture-capture/{capture_token}", response_model=StopCaptureResponse)
async def stop_gesture_capture(
    capture_token: str,
    request: Request,
    _session: UserSession = Depends(get_current_session),
) -> StopCaptureResponse:
    manager: GestureCaptureManager = request.app.state.gesture_capture
    await manager.stop_capture(capture_token)
    return StopCaptureResponse(detail="Gesture capture stopped")
