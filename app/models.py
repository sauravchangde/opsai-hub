"""Database tables.

Use cases keep a full history of score and status changes, so a steering
committee can see why something moved up or down the list. Inspection reports
keep both the AI's first draft and the supervisor's approved version, so the
two can be compared later.
"""
from datetime import datetime, timezone

from sqlalchemy import JSON, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app import db


def utcnow():
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------- use cases

STATUSES = ["idea", "proof_of_concept", "pilot", "rollout", "on_hold", "rejected"]

# Allowed moves. Anything else is refused, so the history stays meaningful.
TRANSITIONS = {
    "idea": {"proof_of_concept", "on_hold", "rejected"},
    "proof_of_concept": {"pilot", "on_hold", "rejected"},
    "pilot": {"rollout", "on_hold", "rejected"},
    "rollout": set(),
    "on_hold": {"idea", "proof_of_concept", "pilot", "rejected"},
    "rejected": {"idea"},
}


class UseCase(db.Model):
    __tablename__ = "use_cases"

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(200))
    problem: Mapped[str] = mapped_column(Text)
    business_unit: Mapped[str] = mapped_column(String(120))
    process: Mapped[str] = mapped_column(String(200))
    data_available: Mapped[str] = mapped_column(Text, default="")
    owner: Mapped[str] = mapped_column(String(120), default="")
    submitted_by: Mapped[str] = mapped_column(String(120), default="")

    # Ratings 1 (low) to 5 (high), entered on the form.
    time_cost_saving: Mapped[int]
    safety_impact: Mapped[int]
    sites_affected: Mapped[int]
    data_readiness_gap: Mapped[int]
    integration_difficulty: Mapped[int]
    risk: Mapped[int]

    # Derived scores (0-100), recomputed whenever ratings or weights change.
    value_score: Mapped[float] = mapped_column(default=0.0)
    effort_score: Mapped[float] = mapped_column(default=0.0)
    priority_score: Mapped[float] = mapped_column(default=0.0)
    quadrant: Mapped[str] = mapped_column(String(40), default="")

    status: Mapped[str] = mapped_column(String(40), default="idea")
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)

    history: Mapped[list["UseCaseEvent"]] = relationship(
        back_populates="use_case", order_by="UseCaseEvent.created_at", cascade="all, delete-orphan"
    )

    def ratings(self):
        return {
            "time_cost_saving": self.time_cost_saving,
            "safety_impact": self.safety_impact,
            "sites_affected": self.sites_affected,
            "data_readiness_gap": self.data_readiness_gap,
            "integration_difficulty": self.integration_difficulty,
            "risk": self.risk,
        }


class UseCaseEvent(db.Model):
    """One row per change: created, rescored, or moved to a new status."""

    __tablename__ = "use_case_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    use_case_id: Mapped[int] = mapped_column(ForeignKey("use_cases.id"))
    kind: Mapped[str] = mapped_column(String(20))  # created | rescored | status
    from_value: Mapped[str] = mapped_column(String(80), default="")
    to_value: Mapped[str] = mapped_column(String(80), default="")
    actor: Mapped[str] = mapped_column(String(120), default="")
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    use_case: Mapped[UseCase] = relationship(back_populates="history")


# ------------------------------------------------- inspection proof of concept

class InspectionReport(db.Model):
    __tablename__ = "inspection_reports"

    id: Mapped[int] = mapped_column(primary_key=True)
    site: Mapped[str] = mapped_column(String(200))
    asset: Mapped[str] = mapped_column(String(200))
    inspector: Mapped[str] = mapped_column(String(120), default="")
    report_text: Mapped[str] = mapped_column(Text)

    # What the model produced, untouched (findings + drafted repair order).
    ai_draft: Mapped[dict] = mapped_column(JSON, default=dict)
    llm_provider: Mapped[str] = mapped_column(String(40), default="")
    # Problems found while checking the model's output (e.g. an unsupported finding).
    warnings: Mapped[list] = mapped_column(JSON, default=list)

    # What the supervisor approved (edited copy of the draft).
    approved: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="draft")  # draft | approved | rejected
    reviewer: Mapped[str] = mapped_column(String(120), default="")
    review_note: Mapped[str] = mapped_column(Text, default="")
    reviewed_at: Mapped[datetime | None] = mapped_column(nullable=True)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
