from datetime import date, datetime, timedelta

from sqlalchemy.orm import Session

from . import models, schemas
from .security import hash_password


# ---- users ----------------------------------------------------------------

def get_user_by_email(db: Session, email: str) -> models.User | None:
    return db.query(models.User).filter(models.User.email == email).first()


def get_user_by_id(db: Session, user_id: int) -> models.User | None:
    return db.query(models.User).filter(models.User.id == user_id).first()


def create_user(db: Session, user_in: schemas.UserCreate) -> models.User:
    user = models.User(
        email=user_in.email,
        hashed_password=hash_password(user_in.password),
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


# ---- history (scoped to a user) -------------------------------------------

def upsert_history_item(
    db: Session, user_id: int, item: schemas.HistoryItemIn
) -> models.HistoryEntry:
    """
    Insert a new HistoryEntry for this user, or merge into their existing
    row for that URL.

    Merge rules:
    - title: overwritten with the latest incoming value (titles can change)
    - last_visit_time: kept as the max of existing vs incoming
    - first_visit_time: kept as the min of existing vs incoming
    - visit_count: kept as the max of existing vs incoming (the extension
      reports chrome's own running visit_count, so we trust the larger
      number rather than adding them, which would double-count on re-sync)
    """
    url_str = str(item.url)
    existing = (
        db.query(models.HistoryEntry)
        .filter(
            models.HistoryEntry.user_id == user_id,
            models.HistoryEntry.url == url_str,
        )
        .first()
    )

    if existing is None:
        entry = models.HistoryEntry(
            user_id=user_id,
            url=url_str,
            title=item.title,
            first_visit_time=item.visit_time,
            last_visit_time=item.visit_time,
            visit_count=item.visit_count,
        )
        db.add(entry)
        return entry

    existing.title = item.title or existing.title
    existing.last_visit_time = max(existing.last_visit_time, item.visit_time)
    existing.first_visit_time = min(existing.first_visit_time, item.visit_time)
    existing.visit_count = max(existing.visit_count, item.visit_count)
    return existing


def upsert_history_batch(
    db: Session, user_id: int, items: list[schemas.HistoryItemIn]
) -> list[models.HistoryEntry]:
    entries = [upsert_history_item(db, user_id, item) for item in items]
    db.commit()
    for entry in entries:
        db.refresh(entry)
    return entries


def get_all_history(
    db: Session, user_id: int, limit: int = 1000
) -> list[models.HistoryEntry]:
    return (
        db.query(models.HistoryEntry)
        .filter(models.HistoryEntry.user_id == user_id)
        .order_by(models.HistoryEntry.last_visit_time.desc())
        .limit(limit)
        .all()
    )


# ---- analytics (written by Celery tasks, read via the API) ----------------

def get_user_stats(db: Session, user_id: int) -> models.UserStats | None:
    return (
        db.query(models.UserStats)
        .filter(models.UserStats.user_id == user_id)
        .first()
    )


def get_reports(
    db: Session, user_id: int, limit: int = 20
) -> list[models.Report]:
    return (
        db.query(models.Report)
        .filter(models.Report.user_id == user_id)
        .order_by(models.Report.created_at.desc())
        .limit(limit)
        .all()
    )


# ---- day summaries (LLM-generated, cached per user/day) --------------------

def get_history_for_day(
    db: Session, user_id: int, day: date
) -> list[models.HistoryEntry]:
    """
    Entries first visited on this specific calendar day -- matches how the
    dashboard's Growth Timeline groups entries (by first_visit_time), so
    the summary describes the same set of rows the person is looking at.
    """
    day_start = datetime(day.year, day.month, day.day)
    day_end = day_start + timedelta(days=1)
    return (
        db.query(models.HistoryEntry)
        .filter(
            models.HistoryEntry.user_id == user_id,
            models.HistoryEntry.first_visit_time >= day_start,
            models.HistoryEntry.first_visit_time < day_end,
        )
        .all()
    )


def get_day_summary(
    db: Session, user_id: int, day: date
) -> models.DaySummary | None:
    return (
        db.query(models.DaySummary)
        .filter(models.DaySummary.user_id == user_id, models.DaySummary.day == day)
        .first()
    )


def upsert_day_summary(
    db: Session, user_id: int, day: date, summary_text: str, model: str
) -> models.DaySummary:
    existing = get_day_summary(db, user_id, day)
    if existing is None:
        existing = models.DaySummary(user_id=user_id, day=day, summary=summary_text, model=model)
        db.add(existing)
    else:
        existing.summary = summary_text
        existing.model = model
    db.commit()
    db.refresh(existing)
    return existing


# ---- whole-history overview (LLM-generated, cached per user) --------------

def get_user_overview(db: Session, user_id: int) -> models.UserOverview | None:
    return (
        db.query(models.UserOverview)
        .filter(models.UserOverview.user_id == user_id)
        .first()
    )


def upsert_user_overview(
    db: Session, user_id: int, summary_text: str, model: str
) -> models.UserOverview:
    existing = get_user_overview(db, user_id)
    if existing is None:
        existing = models.UserOverview(user_id=user_id, summary=summary_text, model=model)
        db.add(existing)
    else:
        existing.summary = summary_text
        existing.model = model
    db.commit()
    db.refresh(existing)
    return existing