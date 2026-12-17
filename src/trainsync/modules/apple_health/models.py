"""The health ingest token of a user (P9.2, ADR 0049): one row for each user who has one."""

from datetime import datetime

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, LargeBinary
from sqlalchemy.orm import Mapped, mapped_column

from trainsync.core.orm import Base, utc_timestamp


class HealthIngestToken(Base):
    """What the user's Shortcut sends with `POST /v1/health/ingest`, as its SHA-256 and found by
    it. The row is exported with the user's data, without the hash."""

    __tablename__ = "health_ingest_tokens"
    # 32 bytes and nothing else: the token itself (43 characters) cannot be stored by mistake.
    __table_args__ = (CheckConstraint("octet_length(token_hash) = 32", name="token_hash"),)

    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    token_hash: Mapped[bytes] = mapped_column(LargeBinary(32), unique=True)
    created_at: Mapped[datetime] = utc_timestamp(default_now=True)
    # Both start anew with a new token: they say whether this one works.
    last_request_at: Mapped[datetime | None] = utc_timestamp(nullable=True)
    last_data_at: Mapped[datetime | None] = utc_timestamp(nullable=True)
