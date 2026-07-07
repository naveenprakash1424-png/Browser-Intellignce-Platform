import json
from datetime import date, datetime, timezone
from typing import List

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator


class UserCreate(BaseModel):
    email: EmailStr
    password: str = Field(..., min_length=8, max_length=128)


class UserLogin(BaseModel):
    email: EmailStr
    password: str


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: EmailStr
    created_at: datetime


class TokenPair(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"


class RefreshRequest(BaseModel):
    refresh_token: str


class AccessTokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"


class HistoryItemIn(BaseModel):
    """A single browsing history entry sent by the extension."""

    # Plain str rather than pydantic's HttpUrl: HttpUrl caps at 2083 chars,
    # but real browsing history includes much longer URLs (OAuth redirect
    # chains, tracking params, etc.) that are still perfectly valid URLs.
    url: str = Field(..., min_length=1, max_length=8192)
    title: str = Field(default="", max_length=1000)
    visit_time: datetime = Field(
        ..., description="Timestamp of the (last) visit, ISO 8601"
    )
    visit_count: int = Field(default=1, ge=0)

    @field_validator("url")
    @classmethod
    def validate_url_scheme(cls, v: str) -> str:
        if not v.startswith(("http://", "https://")):
            raise ValueError("url must start with http:// or https://")
        return v

    @field_validator("visit_time")
    @classmethod
    def normalize_visit_time(cls, v: datetime) -> datetime:
        # SQLite doesn't persist timezone offsets, so a value read back
        # from the DB is always naive. Normalizing every incoming
        # timestamp to naive UTC here keeps both sides comparable and
        # avoids "can't compare offset-naive and offset-aware datetimes".
        if v.tzinfo is not None:
            v = v.astimezone(timezone.utc).replace(tzinfo=None)
        return v


class HistoryBatchIn(BaseModel):
    """A batch of history entries submitted in one request."""

    items: List[HistoryItemIn] = Field(..., min_length=1)


class HistoryBatchResponse(BaseModel):
    status: str
    received: int
    stored: int


class HistoryEntryOut(BaseModel):
    """A persisted history row, as returned by GET /history."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    url: str
    title: str | None
    category: str | None
    first_visit_time: datetime
    last_visit_time: datetime
    visit_count: int


class UserStatsOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    total_sites: int
    total_visits: int
    top_category: str | None
    category_breakdown: dict[str, int] = Field(default_factory=dict)
    trending_categories: list[str] = Field(default_factory=list)
    last_analyzed_at: datetime | None

    @field_validator("category_breakdown", mode="before")
    @classmethod
    def parse_breakdown(cls, v):
        if isinstance(v, str):
            return json.loads(v) if v else {}
        return v or {}

    @field_validator("trending_categories", mode="before")
    @classmethod
    def parse_trending(cls, v):
        if isinstance(v, str):
            return json.loads(v) if v else []
        return v or []


class ReportOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    period_start: datetime
    period_end: datetime
    created_at: datetime
    summary: dict

    @field_validator("summary", mode="before")
    @classmethod
    def parse_summary(cls, v):
        if isinstance(v, str):
            return json.loads(v)
        return v


class AnalysisTriggerResponse(BaseModel):
    status: str
    task_id: str


class DaySummaryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    day: date
    summary: str
    model: str
    created_at: datetime
    cached: bool = False


class UserOverviewOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    summary: str
    model: str
    created_at: datetime
    cached: bool = False