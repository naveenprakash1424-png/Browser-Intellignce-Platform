import logging
from datetime import date
from typing import List

from fastapi import Depends, FastAPI, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.orm import Session

from . import crud, models, schemas
from .auth import get_current_user
from .cache import (
    cache_delete_pattern,
    cache_get,
    cache_set,
    history_key,
    history_pattern,
    reports_key,
    reports_pattern,
    stats_key,
)
from .database import engine, get_db
from .llm import generate_day_summary, generate_user_overview
from .security import (
    create_access_token,
    create_refresh_token,
    decode_token,
    verify_password,
)
from .tasks import run_analysis_for_user

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("browser-intel-backend")

# Creates browser_intel.db and all tables (users, history_entries) on first
# run if they don't already exist. Safe to call every startup.
models.Base.metadata.create_all(bind=engine)

app = FastAPI(
    title="Personal Browser Intelligence API",
    description="Phase 7: on-demand LLM day summaries via the Claude API, cached per user/day.",
    version="0.7.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
def health_check():
    return {"status": "ok"}


# ---- auth -------------------------------------------------------------

@app.post("/auth/register", response_model=schemas.UserOut, status_code=status.HTTP_201_CREATED)
def register(user_in: schemas.UserCreate, db: Session = Depends(get_db)):
    if crud.get_user_by_email(db, user_in.email):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Email is already registered",
        )
    user = crud.create_user(db, user_in)
    logger.info("Registered new user: %s", user.email)
    return user


@app.post("/auth/login", response_model=schemas.TokenPair)
def login(credentials: schemas.UserLogin, db: Session = Depends(get_db)):
    user = crud.get_user_by_email(db, credentials.email)
    if user is None or not verify_password(credentials.password, user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
        )
    return schemas.TokenPair(
        access_token=create_access_token(user.id),
        refresh_token=create_refresh_token(user.id),
    )


@app.post("/auth/refresh", response_model=schemas.AccessTokenOut)
def refresh(payload: schemas.RefreshRequest, db: Session = Depends(get_db)):
    token_data = decode_token(payload.refresh_token, expected_type="refresh")
    user_id = int(token_data.get("sub"))
    user = crud.get_user_by_id(db, user_id)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found"
        )
    return schemas.AccessTokenOut(access_token=create_access_token(user.id))


@app.get("/auth/me", response_model=schemas.UserOut)
def read_current_user(current_user: models.User = Depends(get_current_user)):
    return current_user


# ---- history (requires a valid access token) ---------------------------

@app.post("/history", response_model=schemas.HistoryBatchResponse)
def receive_history(
    batch: schemas.HistoryBatchIn,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    """
    Accept a batch of history items for the authenticated user, upsert each
    by (user, url) so re-syncs never create duplicate rows, and persist.
    """
    entries = crud.upsert_history_batch(db, current_user.id, batch.items)
    logger.info("User %s: upserted %d history item(s)", current_user.email, len(entries))
    cache_delete_pattern(history_pattern(current_user.id))
    return schemas.HistoryBatchResponse(
        status="success", received=len(batch.items), stored=len(entries)
    )


@app.get("/history", response_model=List[schemas.HistoryEntryOut])
def list_history(
    limit: int = 100,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    """Return the authenticated user's stored history, most recent first.
    Cached for a short TTL since the dashboard re-reads this often and the
    underlying data only changes when new history is POSTed."""
    key = history_key(current_user.id, limit)
    cached = cache_get(key)
    if cached is not None:
        return cached

    entries = crud.get_all_history(db, current_user.id, limit=limit)
    result = [schemas.HistoryEntryOut.model_validate(e).model_dump(mode="json") for e in entries]
    cache_set(key, result)
    return result


# ---- background analysis (Celery + Redis) ------------------------------

@app.post("/analysis/run", response_model=schemas.AnalysisTriggerResponse)
def trigger_analysis(current_user: models.User = Depends(get_current_user)):
    """
    Queue the categorize -> stats -> report pipeline for the current user
    right now, instead of waiting for the periodic Celery Beat schedule.
    Returns immediately; the work happens asynchronously in the worker.
    """
    task = run_analysis_for_user.delay(current_user.id)
    return schemas.AnalysisTriggerResponse(status="queued", task_id=task.id)


@app.get("/analytics/stats", response_model=schemas.UserStatsOut)
def get_stats(
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    """
    Latest computed stats snapshot. Empty/zeroed until at least one
    analysis run (POST /analysis/run, or the Beat schedule) has completed.
    Cached in Redis; the Celery task that recomputes stats invalidates
    this key when it writes fresh data, so the cache never serves stale
    numbers past the next analysis run.
    """
    key = stats_key(current_user.id)
    cached = cache_get(key)
    if cached is not None:
        return cached

    stats = crud.get_user_stats(db, current_user.id)
    if stats is None:
        result = schemas.UserStatsOut(
            total_sites=0,
            total_visits=0,
            top_category=None,
            category_breakdown={},
            trending_categories=[],
            last_analyzed_at=None,
        )
    else:
        result = schemas.UserStatsOut.model_validate(stats)

    cache_set(key, result.model_dump(mode="json"))
    return result


@app.get("/analytics/reports", response_model=List[schemas.ReportOut])
def get_reports(
    limit: int = 20,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    """Past generated reports, most recent first. Cached like /analytics/stats."""
    key = reports_key(current_user.id, limit)
    cached = cache_get(key)
    if cached is not None:
        return cached

    reports = crud.get_reports(db, current_user.id, limit=limit)
    result = [schemas.ReportOut.model_validate(r).model_dump(mode="json") for r in reports]
    cache_set(key, result)
    return result


# ---- LLM day summaries (on-demand, cached per user/day) -----------------

@app.get("/analytics/day-summary", response_model=schemas.DaySummaryOut)
def get_day_summary(
    day: date,
    force: bool = False,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    """
    Returns a 1-2 sentence LLM-generated overview of the given day's
    browsing activity (grouped by first_visit_time, matching the
    dashboard's Growth Timeline). Cached in the day_summaries table --
    pass force=true to regenerate even if a cached summary exists.
    """
    if not force:
        existing = crud.get_day_summary(db, current_user.id, day)
        if existing is not None:
            result = schemas.DaySummaryOut.model_validate(existing)
            result.cached = True
            return result

    entries = crud.get_history_for_day(db, current_user.id, day)
    if not entries:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No history found for this day.",
        )

    try:
        summary_text, model_used = generate_day_summary(entries)
    except RuntimeError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc))

    saved = crud.upsert_day_summary(db, current_user.id, day, summary_text, model_used)
    result = schemas.DaySummaryOut.model_validate(saved)
    result.cached = False
    return result


@app.get("/analytics/overview", response_model=schemas.UserOverviewOut)
def get_user_overview(
    force: bool = False,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    """
    Returns a 3-5 sentence LLM-generated profile covering the user's
    entire history (date range, category totals, top domains) -- a
    holistic overview rather than a single day's summary. Cached in the
    user_overviews table; pass force=true to regenerate.
    """
    if not force:
        existing = crud.get_user_overview(db, current_user.id)
        if existing is not None:
            result = schemas.UserOverviewOut.model_validate(existing)
            result.cached = True
            return result

    entries = crud.get_all_history(db, current_user.id, limit=5000)
    if not entries:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No history found yet.",
        )

    try:
        summary_text, model_used = generate_user_overview(entries)
    except RuntimeError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc))

    saved = crud.upsert_user_overview(db, current_user.id, summary_text, model_used)
    result = schemas.UserOverviewOut.model_validate(saved)
    result.cached = False
    return result