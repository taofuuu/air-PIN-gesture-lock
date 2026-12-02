from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel

from app.dependencies import get_current_session
from app.models import UserSession
from app.services.gesture_capture import GestureCaptureManager, WandBusyError

router = APIRouter(prefix="/api", tags=["gesture-capture"])


class GestureCaptureResponse(BaseModel):
    capture_token: str
    expires_in_seconds: float
    expires_at: datetime


class StopCaptureResponse(BaseModel):
    detail: str


@router.post(
    "/gesture-capture",
    response_model=GestureCaptureResponse,
    status_code=status.HTTP_201_CREATED,
)
async def start_gesture_capture(
    request: Request,
    session: UserSession = Depends(get_current_session),
) -> GestureCaptureResponse:
    manager: GestureCaptureManager = request.app.state.gesture_capture
    try:
        capture = await manager.start_capture(
            owner_token_id=session.token_id,
            owner_user_id=session.user_id,
        )
    except WandBusyError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="wand busy",
        )
    return GestureCaptureResponse(**capture)


@router.delete("/gesture-capture/{capture_token}", response_model=StopCaptureResponse)
async def stop_gesture_capture(
    capture_token: str,
    request: Request,
    _session: UserSession = Depends(get_current_session),
) -> StopCaptureResponse:
    manager: GestureCaptureManager = request.app.state.gesture_capture
    await manager.stop_capture(capture_token)
    return StopCaptureResponse(detail="Gesture capture stopped")
