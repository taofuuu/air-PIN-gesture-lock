import asyncio
from contextlib import asynccontextmanager
import logging

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.exc import SQLAlchemyError

from app.config import Settings, get_settings
from app.database import init_db
from app.routers import auth, health, ws
from app.services.mqtt_bridge import MqttBridgeService
from app.services.ws_hub import WebSocketHub

logger = logging.getLogger(__name__)


def create_app(settings_override: Settings | None = None) -> FastAPI:
    settings = settings_override or get_settings()
    ws_hub = WebSocketHub()
    mqtt_bridge = MqttBridgeService(settings=settings, ws_hub=ws_hub)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if settings.auto_create_tables:
            try:
                init_db()
            except SQLAlchemyError as exc:
                logger.warning("Skipping startup table creation (database unreachable): %s", exc)
        mqtt_bridge.start(asyncio.get_running_loop())
        try:
            yield
        finally:
            mqtt_bridge.stop()

    app = FastAPI(
        title="Air PIN Gesture Lock API",
        version="0.2.0",
        lifespan=lifespan,
    )
    app.state.ws_hub = ws_hub
    app.state.mqtt_bridge = mqtt_bridge

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(health.router)
    app.include_router(auth.router)
    app.include_router(ws.router)
    return app


app = create_app()
