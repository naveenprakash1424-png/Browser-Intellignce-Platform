from datetime import datetime, timezone

from sqlalchemy import (
    Column,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import relationship

from .database import Base


def utcnow():
    return datetime.now(timezone.utc)


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    email = Column(String(320), unique=True, index=True, nullable=False)
    hashed_password = Column(String(255), nullable=False)

    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)

    history_entries = relationship(
        "HistoryEntry", back_populates="owner", cascade="all, delete-orphan"
    )


class HistoryEntry(Base):
    """
    One row per (user, url). Re-visits update the existing row (later
    last_visit_time, higher visit_count) instead of creating duplicates.
    """

    __tablename__ = "history_entries"
    __table_args__ = (
        UniqueConstraint("user_id", "url", name="uq_history_user_url"),
    )

    id = Column(Integer, primary_key=True, index=True)

    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    owner = relationship("User", back_populates="history_entries")

    # indexed (not globally unique anymore -- uniqueness is per-user via
    # the composite constraint above) so two users can each have their
    # own row for the same URL.
    url = Column(String(8192), index=True, nullable=False)

    title = Column(String(1000), nullable=True)
    category = Column(String(50), nullable=True, index=True)

    first_visit_time = Column(DateTime(timezone=True), nullable=False)
    last_visit_time = Column(DateTime(timezone=True), nullable=False, index=True)

    visit_count = Column(Integer, nullable=False, default=1)

    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at = Column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )


class UserStats(Base):
    """
    One row per user: the latest snapshot produced by the background
    analysis job. Overwritten in place each run (not historized) --
    Report below keeps the point-in-time history.
    """

    __tablename__ = "user_stats"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(
        Integer, ForeignKey("users.id"), unique=True, nullable=False, index=True
    )

    total_sites = Column(Integer, nullable=False, default=0)
    total_visits = Column(Integer, nullable=False, default=0)
    top_category = Column(String(50), nullable=True)
    # JSON-encoded {"category": visit_count, ...}, sorted desc by count
    category_breakdown = Column(String(2000), nullable=True)
    # JSON-encoded list of categories whose visit share grew vs the prior period
    trending_categories = Column(String(1000), nullable=True)

    last_analyzed_at = Column(DateTime(timezone=True), nullable=True)


class Report(Base):
    """A generated point-in-time analysis snapshot, kept for history."""

    __tablename__ = "reports"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)

    period_start = Column(DateTime(timezone=True), nullable=False)
    period_end = Column(DateTime(timezone=True), nullable=False)

    # JSON-encoded summary: totals, category breakdown, new topics, etc.
    summary = Column(String(4000), nullable=False)

    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)


class DaySummary(Base):
    """
    One cached LLM-generated overview per (user, calendar day). Generated
    on demand (when the dashboard asks for a given day), not proactively
    for all history -- keeps API cost proportional to what's actually
    viewed. `day` is stored as a plain date (no time component).
    """

    __tablename__ = "day_summaries"
    __table_args__ = (
        UniqueConstraint("user_id", "day", name="uq_day_summary_user_day"),
    )

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)

    day = Column(Date, nullable=False, index=True)
    summary = Column(String(2000), nullable=False)
    model = Column(String(100), nullable=False)

    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)


class UserOverview(Base):
    """
    One cached LLM-generated profile/overview per user, covering their
    entire history (not a single day). Overwritten in place on
    regeneration -- only the latest overview is kept.
    """

    __tablename__ = "user_overviews"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(
        Integer, ForeignKey("users.id"), unique=True, nullable=False, index=True
    )

    summary = Column(String(3000), nullable=False)
    model = Column(String(100), nullable=False)

    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at = Column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )