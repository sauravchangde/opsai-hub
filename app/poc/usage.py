"""Daily cap on model calls, so a public demo can't run up the Azure bill.

Every call to the model (including the one retry) takes one slot from today's
budget (UTC day). The count lives in the database, so it holds across web
workers and restarts. The increment is a single conditional UPDATE, so two
requests at the same moment can't both take the last slot.
"""
from datetime import datetime, timezone

from sqlalchemy import Date, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Mapped, mapped_column

from app import db
from app.poc.llm import LLMError


class LlmUsage(db.Model):
    __tablename__ = "llm_usage"

    day: Mapped[datetime] = mapped_column(Date, primary_key=True)
    calls: Mapped[int] = mapped_column(default=0)


def today():
    return datetime.now(timezone.utc).date()


def calls_today():
    row = db.session.get(LlmUsage, today())
    return row.calls if row else 0


def take_slot(limit):
    """Count one model call. Raises LLMError when today's limit is used up."""
    day = today()
    if db.session.get(LlmUsage, day) is None:
        try:
            with db.session.begin_nested():
                db.session.add(LlmUsage(day=day, calls=0))
        except IntegrityError:
            pass  # another request created today's row first
    result = db.session.execute(
        update(LlmUsage).where(LlmUsage.day == day, LlmUsage.calls < limit).values(calls=LlmUsage.calls + 1)
    )
    db.session.commit()
    if result.rowcount != 1:
        raise LLMError(f"The daily limit of {limit} model calls has been reached. It resets at midnight UTC.")


class CappedLLM:
    """Wraps an LLM client and enforces the daily call limit before each call."""

    def __init__(self, inner, limit):
        self.inner = inner
        self.limit = limit
        self.name = inner.name

    def complete(self, system, user):
        take_slot(self.limit)
        return self.inner.complete(system, user)
