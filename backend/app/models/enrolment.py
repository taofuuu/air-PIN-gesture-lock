import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, Text, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class Enrolment(Base):
    """One slot on the lock (ADR 0008). A slot whose user_id is NULL is retired and never reused."""

    __tablename__ = "enrolments"
    __table_args__ = {"sqlite_autoincrement": True}  # SQLite would otherwise hand out a deleted max id again

    slot: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class EnrolmentRecording(Base):
    """One enrolment recording, the seven-column CSV ml/collect.py writes, stored as received (ADR 0009)."""

    __tablename__ = "enrolment_recordings"

    slot: Mapped[int] = mapped_column(
        Integer, ForeignKey("enrolments.slot", ondelete="CASCADE"), primary_key=True
    )
    take: Mapped[int] = mapped_column(Integer, primary_key=True)
    csv: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class EnrolmentSyncState(Base):
    """Records when the lock last rebuilt or matched an enrolled slot (ADR 0005, #64)."""

    __tablename__ = "enrolment_sync_states"

    slot: Mapped[int] = mapped_column(
        Integer, ForeignKey("enrolments.slot", ondelete="CASCADE"), primary_key=True
    )
    synced_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
