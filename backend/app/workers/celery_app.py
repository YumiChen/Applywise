"""Celery application. Queues are declared up front so later milestones slot in cleanly."""

from celery import Celery
from celery.schedules import crontab
from kombu import Queue

from app.config import get_settings
from app.logging import configure_logging

settings = get_settings()
configure_logging(settings.log_level)

celery_app = Celery("applywise", broker=settings.redis_url, backend=settings.redis_url)

QUEUES = (
    "default",
    "ingestion",
    "matching",
    "applications",
    # Short, frequent status checks of cloud browser sessions; kept apart so long tasks
    # (tailoring, ingestion) never delay taking control away from the agent.
    "browser",
    "browser_cleanup",
    "notifications",
)

celery_app.conf.update(
    task_queues=[Queue(name) for name in QUEUES],
    task_default_queue="default",
    task_routes={
        "app.workers.tasks.send_magic_link_email": {"queue": "notifications"},
        "app.workers.tasks.purge_expired_auth_records": {"queue": "default"},
        "app.workers.tasks.extract_resume": {"queue": "default"},
        "app.workers.tasks.requeue_stuck_extractions": {"queue": "default"},
        "app.workers.tasks.ingest_catalog": {"queue": "ingestion"},
        "app.workers.tasks.ingest_for_user": {"queue": "ingestion"},
        "app.workers.tasks.run_matching": {"queue": "matching"},
        "app.workers.tasks.ai_score_matches": {"queue": "matching"},
        "app.workers.tasks.dispatch_due_discovery": {"queue": "default"},
        "app.workers.tasks.mark_stale_jobs": {"queue": "default"},
        "app.workers.tasks.tailor_resume": {"queue": "applications"},
        "app.workers.tasks.write_cover_letter": {"queue": "applications"},
        "app.workers.tasks.read_job_link": {"queue": "default"},
        "app.workers.tasks.requeue_stuck_tailoring": {"queue": "default"},
        "app.workers.tasks.advance_browser_session": {"queue": "browser"},
        "app.workers.tasks.stop_browser_session": {"queue": "browser_cleanup"},
        "app.workers.tasks.reconcile_browser_sessions": {"queue": "browser_cleanup"},
    },
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    result_expires=3600,
    # Durability: ack only after completion, re-deliver if a worker dies mid-task.
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    broker_connection_retry_on_startup=True,
    broker_transport_options={"visibility_timeout": 7200},
    timezone="UTC",
    enable_utc=True,
    beat_schedule={
        "purge-expired-auth-records": {
            "task": "app.workers.tasks.purge_expired_auth_records",
            "schedule": crontab(minute=17),
        },
        "requeue-stuck-extractions": {
            "task": "app.workers.tasks.requeue_stuck_extractions",
            "schedule": crontab(minute="*/10"),
        },
        # The dataset is rebuilt every few hours; hourly checks pick up each build once.
        "ingest-job-catalog": {
            "task": "app.workers.tasks.ingest_catalog",
            "schedule": crontab(minute=25),
        },
        "dispatch-due-discovery": {
            "task": "app.workers.tasks.dispatch_due_discovery",
            "schedule": crontab(minute="*/5"),
        },
        "requeue-stuck-tailoring": {
            "task": "app.workers.tasks.requeue_stuck_tailoring",
            "schedule": crontab(minute="*/10"),
        },
        "reconcile-browser-sessions": {
            "task": "app.workers.tasks.reconcile_browser_sessions",
            "schedule": crontab(minute="*"),
        },
        "mark-stale-jobs": {
            "task": "app.workers.tasks.mark_stale_jobs",
            "schedule": crontab(minute=40, hour=3),
        },
    },
)

celery_app.autodiscover_tasks(["app.workers"])
