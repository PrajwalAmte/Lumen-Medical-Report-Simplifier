"""Periodic retention cleanup inside the API process."""

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.interval import IntervalTrigger

from app.core.config import settings
from app.core.logging import get_logger
from app.db.session import SessionLocal
from app.services.job_lifecycle import cleanup_old_jobs

logger = get_logger(__name__)

_scheduler = BackgroundScheduler()


def run_cleanup_job() -> None:
    try:
        with SessionLocal() as db:
            logger.info("Scheduled cleanup result: %s", cleanup_old_jobs(db))
    except Exception:
        logger.exception("Scheduled cleanup failed")


def start_scheduler() -> None:
    _scheduler.add_job(
        run_cleanup_job,
        trigger=IntervalTrigger(hours=settings.CLEANUP_INTERVAL_HOURS),
        id="retention_cleanup",
        replace_existing=True,
    )
    _scheduler.start()


def stop_scheduler() -> None:
    if _scheduler.running:
        _scheduler.shutdown(wait=False)
