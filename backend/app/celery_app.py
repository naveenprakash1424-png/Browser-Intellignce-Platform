import os

from celery import Celery
from celery.schedules import crontab

REDIS_URL = os.environ.get("REDIS_URL", "redis://localhost:6379/0")

celery_app = Celery(
    "browser_intel",
    broker=REDIS_URL,
    backend=REDIS_URL,
    include=["app.tasks"],
)

celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
)

# Runs independently of any API request, per the "Background Processing"
# responsibility in the project spec. Every 30 minutes here for easy local
# testing -- switch to crontab(hour=2, minute=0) for a real once-a-day job.
celery_app.conf.beat_schedule = {
    "run-analysis-every-30-minutes": {
        "task": "app.tasks.run_scheduled_analysis",
        "schedule": crontab(minute="*/30"),
    },
}
