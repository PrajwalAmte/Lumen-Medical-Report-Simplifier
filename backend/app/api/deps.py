from typing import Generator

from fastapi import Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.core.constants import JOB_STATUS_EXPIRED
from app.db.session import SessionLocal
from app.models.job import Job


def get_db() -> Generator[Session, None, None]:
    with SessionLocal() as db:
        yield db


def get_job(job_id: str, db: Session = Depends(get_db)) -> Job:
    """Path dependency: the job, or 404 (unknown) / 410 (expired)."""
    job = db.get(Job, job_id)
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")
    if job.status == JOB_STATUS_EXPIRED:
        raise HTTPException(
            status_code=status.HTTP_410_GONE,
            detail="This analysis has expired and is no longer available. Please upload your report again.",
        )
    return job
