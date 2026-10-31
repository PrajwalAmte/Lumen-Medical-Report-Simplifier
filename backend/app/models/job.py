from sqlalchemy import Column, DateTime, Index, Integer, String, Text

from app.core.constants import JOB_STATUS_QUEUED, STAGE_UPLOADING
from app.db.base import Base, utcnow


class Job(Base):
    __tablename__ = "jobs"
    __table_args__ = (
        # Serves the retention queries in job_lifecycle (status + age).
        Index("ix_jobs_status_created_at", "status", "created_at"),
    )

    id = Column(String, primary_key=True)
    file_path = Column(String, nullable=False)
    locale = Column(String, default="en-IN")
    context = Column(String, default="auto")
    status = Column(String, default=JOB_STATUS_QUEUED)
    stage = Column(String, default=STAGE_UPLOADING)
    progress = Column(Integer, default=0)
    # Patient-facing failure reason (see app.core.errors) — never a stack trace.
    error_message = Column(Text, nullable=True)
    # Incremented every time a worker claims the job; caps crash-loop retries.
    attempts = Column(Integer, default=0, nullable=False, server_default="0")
    created_at = Column(DateTime(timezone=True), default=utcnow)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
