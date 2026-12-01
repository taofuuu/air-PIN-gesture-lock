import uuid
from datetime import datetime

from sqlalchemy import BigInteger, Boolean, CheckConstraint, DateTime, ForeignKey, Integer, String, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base

BigIntPK = BigInteger().with_variant(Integer, "sqlite")


class UnlockLog(Base):
    __tablename__ = "unlock_logs"
    __table_args__ = (
        CheckConstraint(
            "event_type IN ('REMOTE_OPEN', 'UNLOCK_OK', 'UNLOCK_FAIL')",
            name="ck_unlock_logs_event_type",
        ),
        CheckConstraint("source IN ('WEB', 'HARDWARE')", name="ck_unlock_logs_source"),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    event_type: Mapped[str] = mapped_column(String(32), nullable=False)
    source: Mapped[str] = mapped_column(String(16), nullable=False)
    success: Mapped[bool] = mapped_column(Boolean, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), index=True
    )

    user = relationship("User", back_populates="unlock_logs")
