"""
Data retention: finished jobs expire after JOB_EXPIRY_DAYS (their uploaded
file is deleted) and expired rows are purged after JOB_HARD_DELETE_DAYS.
"""

from datetime import timedelta

from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.constants import JOB_STATUS_COMPLETED, JOB_STATUS_EXPIRED, JOB_STATUS_FAILED
from app.core.logging import get_logger
from app.db.base import utcnow
from app.models.job import Job
from app.services.storage import delete_file

logger = get_logger(__name__)

# Never touch queued/processing jobs, however old (e.g. after a worker backlog).
_FINISHED = (JOB_STATUS_COMPLETED, JOB_STATUS_FAILED)


def mark_expired_jobs(db: Session) -> int:
    cutoff = utcnow() - timedelta(days=settings.JOB_EXPIRY_DAYS)
    jobs = db.query(Job).filter(Job.created_at < cutoff, Job.status.in_(_FINISHED)).all()
    for job in jobs:
        job.status = JOB_STATUS_EXPIRED
    db.commit()
    return len(jobs)


def delete_old_job_files(db: Session) -> int:
    cutoff = utcnow() - timedelta(days=settings.JOB_EXPIRY_DAYS)
    jobs = db.query(Job).filter(
        Job.created_at < cutoff,
        Job.status.in_((*_FINISHED, JOB_STATUS_EXPIRED)),
    ).all()
    deleted = 0
    for job in jobs:
        if not job.file_path:
            continue
        try:
            delete_file(job.file_path)
            deleted += 1
        except Exception as exc:
            logger.warning("Failed to delete stored file %s: %s", job.file_path, exc)
    return deleted


def purge_expired_jobs(db: Session) -> int:
    cutoff = utcnow() - timedelta(days=settings.JOB_HARD_DELETE_DAYS)
    jobs = db.query(Job).filter(Job.status == JOB_STATUS_EXPIRED, Job.updated_at < cutoff).all()
    for job in jobs:
        db.delete(job)
    db.commit()
    return len(jobs)


def cleanup_old_jobs(db: Session) -> dict:
    try:
        summary = {
            "expired_jobs": mark_expired_jobs(db),
            "deleted_files": delete_old_job_files(db),
            "purged_jobs": purge_expired_jobs(db),
        }
    except Exception:
        db.rollback()
        raise
    logger.info("Cleanup complete: %s", summary)
    return summary
