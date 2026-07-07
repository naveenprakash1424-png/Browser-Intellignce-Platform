import json
from collections import Counter
from datetime import datetime, timedelta, timezone

from . import models
from .cache import cache_delete, cache_delete_pattern, reports_pattern, stats_key
from .categorization import categorize_url
from .celery_app import celery_app
from .database import SessionLocal


@celery_app.task(name="app.tasks.categorize_entries_for_user")
def categorize_entries_for_user(user_id: int) -> dict:
    """
    Recompute the category for every one of this user's entries.

    Deliberately re-categorizes ALL entries every run (not just ones with
    category IS NULL) so that improvements to the categorization rules in
    categorization.py retroactively apply to already-synced history,
    instead of leaving old entries permanently stuck with whatever
    category they got assigned the first time.
    """
    db = SessionLocal()
    try:
        entries = (
            db.query(models.HistoryEntry)
            .filter(models.HistoryEntry.user_id == user_id)
            .all()
        )
        changed = 0
        for entry in entries:
            new_category = categorize_url(entry.url)
            if new_category != entry.category:
                entry.category = new_category
                changed += 1
        db.commit()
        return {"user_id": user_id, "total": len(entries), "changed": changed}
    finally:
        db.close()


@celery_app.task(name="app.tasks.calculate_stats_for_user")
def calculate_stats_for_user(user_id: int) -> dict:
    """
    Recompute UserStats: totals, category breakdown, and which categories
    are "trending" (higher visit share in the last 7 days than the 7 days
    before that) -- this is the "repeated interests / trends" requirement.
    """
    db = SessionLocal()
    try:
        entries = (
            db.query(models.HistoryEntry)
            .filter(models.HistoryEntry.user_id == user_id)
            .all()
        )

        total_sites = len(entries)
        total_visits = sum(e.visit_count for e in entries)

        category_counts: Counter[str] = Counter()
        for e in entries:
            category_counts[e.category or "Other"] += e.visit_count
        breakdown = dict(category_counts.most_common())
        top_category = next(iter(breakdown), None)

        now_naive = datetime.now(timezone.utc).replace(tzinfo=None)
        last_week_start = now_naive - timedelta(days=7)
        prior_week_start = now_naive - timedelta(days=14)

        recent_counts: Counter[str] = Counter()
        prior_counts: Counter[str] = Counter()
        for e in entries:
            cat = e.category or "Other"
            if e.last_visit_time >= last_week_start:
                recent_counts[cat] += e.visit_count
            elif e.last_visit_time >= prior_week_start:
                prior_counts[cat] += e.visit_count

        trending = [
            cat for cat, count in recent_counts.items()
            if count > prior_counts.get(cat, 0)
        ]

        stats = (
            db.query(models.UserStats)
            .filter(models.UserStats.user_id == user_id)
            .first()
        )
        if stats is None:
            stats = models.UserStats(user_id=user_id)
            db.add(stats)

        stats.total_sites = total_sites
        stats.total_visits = total_visits
        stats.top_category = top_category
        stats.category_breakdown = json.dumps(breakdown)
        stats.trending_categories = json.dumps(trending)
        stats.last_analyzed_at = datetime.now(timezone.utc)
        db.commit()

        cache_delete(stats_key(user_id))

        return {
            "user_id": user_id,
            "total_sites": total_sites,
            "total_visits": total_visits,
            "top_category": top_category,
            "trending": trending,
        }
    finally:
        db.close()


@celery_app.task(name="app.tasks.generate_report_for_user")
def generate_report_for_user(user_id: int) -> dict:
    """Snapshot the last 24h of activity into a Report row."""
    db = SessionLocal()
    try:
        now = datetime.now(timezone.utc)
        period_start = now - timedelta(days=1)
        period_start_naive = period_start.replace(tzinfo=None)

        entries = (
            db.query(models.HistoryEntry)
            .filter(
                models.HistoryEntry.user_id == user_id,
                models.HistoryEntry.last_visit_time >= period_start_naive,
            )
            .all()
        )

        category_counts: Counter[str] = Counter()
        for e in entries:
            category_counts[e.category or "Other"] += e.visit_count

        summary = {
            "sites_visited": len(entries),
            "total_visits": sum(e.visit_count for e in entries),
            "category_breakdown": dict(category_counts.most_common()),
            "top_sites": [
                {"url": e.url, "title": e.title, "visit_count": e.visit_count}
                for e in sorted(entries, key=lambda x: x.visit_count, reverse=True)[:5]
            ],
        }

        report = models.Report(
            user_id=user_id,
            period_start=period_start,
            period_end=now,
            summary=json.dumps(summary),
        )
        db.add(report)
        db.commit()
        db.refresh(report)

        cache_delete_pattern(reports_pattern(user_id))

        return {"user_id": user_id, "report_id": report.id}
    finally:
        db.close()


@celery_app.task(name="app.tasks.run_analysis_for_user")
def run_analysis_for_user(user_id: int) -> dict:
    """The full pipeline for one user: categorize -> stats -> report."""
    categorize_entries_for_user(user_id)
    calculate_stats_for_user(user_id)
    generate_report_for_user(user_id)
    return {"user_id": user_id, "status": "complete"}


@celery_app.task(name="app.tasks.run_scheduled_analysis")
def run_scheduled_analysis() -> dict:
    """
    The periodic entry point (see celery_app.py's beat_schedule). Fans out
    one run_analysis_for_user job per user so a slow user doesn't block
    everyone else.
    """
    db = SessionLocal()
    try:
        user_ids = [row[0] for row in db.query(models.User.id).all()]
    finally:
        db.close()

    for uid in user_ids:
        run_analysis_for_user.delay(uid)

    return {"users_queued": len(user_ids)}