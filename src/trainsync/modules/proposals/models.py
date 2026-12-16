"""What a weekly review proposes to change in a user's program (P9.5, ADR 0045) or in the targets
of their nutrition profile (P9.6, ADR 0046), and what a language model drafted for their program
(P9.7, ADR 0047)."""

from datetime import date, datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from trainsync.core.orm import Base, check_in, owner_id, utc_timestamp


class ProposalKind(StrEnum):
    """What a proposal changes."""

    PROGRAM = "program"
    NUTRITION = "nutrition"  # calorie and protein targets (P9.6)


class ProposalSource(StrEnum):
    """What made a proposal."""

    RULES = "rules"  # the weekly review's fixed rules
    LLM = "llm"  # a draft the user asked a language model for (P9.7); of a program alone


class ProposalStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"  # by the user: all its changes or a selection
    REJECTED = "rejected"  # by the user, with an optional note
    # Still pending when a later week was reviewed; a draft, also when a review wrote anything.
    EXPIRED = "expired"
    # Minor changes the review applied itself (`auto_apply_minor`); never a draft (ADR 0047).
    APPLIED = "applied"


# The user's note on a rejection, and the size in bytes of each JSON column's text: the largest
# program the API accepts, with every lift changed, stays below it (`test_proposal_size.py`).
MAX_NOTE_LENGTH = 500
MAX_JSON_BYTES = 131072


def _json_list(column: str) -> str:
    """A JSON array that is not empty. `<> '[]'`, not `jsonb_array_length`: PostgreSQL does not
    promise the order of an `AND`, and the length of an object raises instead of refusing."""
    return (
        f"jsonb_typeof({column}) = 'array' AND {column} <> '[]'::jsonb AND "
        f"octet_length({column}::text) <= {MAX_JSON_BYTES}"
    )


class Proposal(Base):
    """One list of changes with its reasons, read, approved and rejected as one."""

    __tablename__ = "proposals"
    __table_args__ = (
        CheckConstraint(check_in("kind", ProposalKind), name="kind"),
        CheckConstraint(check_in("source", ProposalSource), name="source"),
        CheckConstraint(check_in("status", ProposalStatus), name="status"),
        # A program proposal names its program and the version it was computed against; a proposal
        # of another kind names neither.
        CheckConstraint(
            "(kind = 'program') = (program_id IS NOT NULL) AND "
            "(kind = 'program') = (base_version IS NOT NULL)",
            name="program",
        ),
        CheckConstraint("base_version IS NULL OR base_version >= 1", name="base_version"),
        CheckConstraint("(status = 'pending') = (decided_at IS NULL)", name="decided"),
        # A program proposal names the version it wrote once it is approved or applied; nothing
        # else names one.
        CheckConstraint(
            "(kind = 'program' AND status IN ('approved', 'applied')) = "
            "(applied_version IS NOT NULL)",
            name="applied",
        ),
        CheckConstraint(
            "applied_version IS NULL OR applied_version > base_version", name="applied_version"
        ),
        # An approved or applied proposal of any kind says which of its changes went in.
        CheckConstraint(
            "(status IN ('approved', 'applied')) = (applied_changes IS NOT NULL) AND "
            "(applied_changes IS NULL OR cardinality(applied_changes) >= 1)",
            name="applied_changes",
        ),
        # The review applies minor changes of a program alone: a target is the user's to approve
        # (ADR 0046).
        CheckConstraint(
            "kind <> 'nutrition' OR status <> 'applied'", name="nutrition_never_applied"
        ),
        CheckConstraint(
            "note IS NULL OR (status = 'rejected' AND "
            f"char_length(note) BETWEEN 1 AND {MAX_NOTE_LENGTH})",
            name="note",
        ),
        CheckConstraint(_json_list("payload"), name="payload"),
        CheckConstraint(_json_list("reasons"), name="reasons"),
        # The list: a user's proposals newest first, by id.
        Index("ix_proposals_user_id", "user_id", "id"),
        # The cascade from a deleted program, and the look-up of a program's review of one week.
        Index("ix_proposals_program_id", "program_id", "review_date"),
        # At most one pending proposal per program; one without a program is not counted.
        Index(
            "uq_proposals_pending_program",
            "program_id",
            unique=True,
            postgresql_where=text("status = 'pending'"),
        ),
        # At most one pending nutrition proposal per user.
        Index(
            "uq_proposals_pending_nutrition",
            "user_id",
            unique=True,
            postgresql_where=text("status = 'pending' AND kind = 'nutrition'"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = owner_id()
    kind: Mapped[str] = mapped_column(String(16))
    program_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("programs.id", ondelete="CASCADE")
    )
    # The program's version the changes were computed against: once the program has another one
    # the proposal is stale, and an approval refuses it.
    base_version: Mapped[int | None] = mapped_column(Integer)
    source: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16), server_default=text("'pending'"))
    # As JSON, in order: `ProposedChange` and `Reason` of `changes.py`, for a nutrition proposal
    # `ProposedTarget` and `NutritionReason` of `nutrition/changes.py`.
    payload: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    reasons: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    # The Sunday it reviews, of a draft the day it was asked for; in the user's time zone then.
    review_date: Mapped[date] = mapped_column(Date)
    applied_version: Mapped[int | None] = mapped_column(Integer)
    # The indexes into `payload` of the changes that went in, ascending: the user's selection, or
    # all.
    applied_changes: Mapped[list[int] | None] = mapped_column(ARRAY(Integer))
    # The user's own words: never logged.
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = utc_timestamp(default_now=True)
    decided_at: Mapped[datetime | None] = utc_timestamp(nullable=True)
