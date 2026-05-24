from celery import Celery
from celery.schedules import crontab

from app.config import get_settings


settings = get_settings()

celery_app = Celery(
    "clippingbot",
    broker=settings.redis_url,
    backend=settings.redis_url,
    include=["app.workers.tasks"],
)

celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    timezone="Asia/Jakarta",
    enable_utc=True,
    task_routes={
        "app.workers.tasks.download_job": {"queue": "download_queue"},
        "app.workers.tasks.analyze_job": {"queue": "analysis_queue"},
        "app.workers.tasks.render_clip": {"queue": "render_queue"},
        "app.workers.tasks.cleanup_storage": {"queue": "analysis_queue"},
    },
    beat_schedule={
        "cleanup-storage-every-30-minutes": {
            "task": "app.workers.tasks.cleanup_storage",
            "schedule": crontab(minute="*/30"),
        }
    },
)

