"""
Job repository: every state transition of a Job row goes through here.

    queued ──claim──▶ processing ──advance(stage)──▶ … ──complete──▶ completed
                          │                                   
                          └──────────────fail─────────────────▶ failed
    processing (stuck) ──requeue_stuck──▶ queued | failed (attempts exhausted)

Methods commit their own transaction; callers roll back on exceptions.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta
from typing import List, Optional

from sqlalchemy.orm import Session

from app.core.constants import (
    DEFAULT_PROGRESS_BY_STAGE,
    JOB_STATUS_COMPLETED,
    JOB_STATUS_FAILED,
    JOB_STATUS_PROCESSING,
    JOB_STATUS_QUEUED,
    STAGE_DONE,
    STAGE_EXTRACTING_TEXT,
    STAGE_FAILED,
    STAGE_UPLOADING,
)
from app.db.base import utcnow
from app.models.job import Job
from app.models.result import Result


@dataclass
class StuckJobReport:
    requeued: List[str] = field(default_factory=list)
    failed: List[str] = field(default_factory=list)


class JobStore:
    def __init__(self, db: Session):
        self.db = db

    def get(self, job_id: str) -> Optional[Job]:
        return self.db.get(Job, job_id)

    def claim(self, job_id: str) -> Optional[Job]:
        """Atomically move a job from queued → processing.

        The Redis consumer and the DB poller can both deliver the same job,
        and several workers may run; only the caller whose UPDATE flips the
        row gets the job back.
        """
        claimed = (
            self.db.query(Job)
            .filter(Job.id == job_id, Job.status == JOB_STATUS_QUEUED)
            .update(
                {
                    Job.status: JOB_STATUS_PROCESSING,
                    Job.stage: STAGE_EXTRACTING_TEXT,
                    Job.progress: DEFAULT_PROGRESS_BY_STAGE[STAGE_EXTRACTING_TEXT],
                    Job.attempts: Job.attempts + 1,
                    Job.updated_at: utcnow(),
                },
                synchronize_session=False,
            )
        )
        self.db.commit()
        return self.get(job_id) if claimed == 1 else None

    def advance(self, job: Job, stage: str) -> None:
        job.stage = stage
        job.progress = DEFAULT_PROGRESS_BY_STAGE[stage]
        self.db.commit()

    def complete(self, job: Job, result_json: dict, *, processing_time: int, llm_provider: str, model: str) -> None:
        """Store the result and mark the job completed in one transaction,
        so a reader never sees a completed job without its result."""
        self.db.add(Result(
            job_id=job.id,
            result_json=result_json,
            confidence=result_json.get("confidence_score", 0.0),
            processing_time=processing_time,
            llm_provider=llm_provider,
            model=model,
            cached=False,
        ))
        job.status = JOB_STATUS_COMPLETED
        job.stage = STAGE_DONE
        job.progress = DEFAULT_PROGRESS_BY_STAGE[STAGE_DONE]
        self.db.commit()

    def fail(self, job_id: str, message: str) -> None:
        job = self.get(job_id)
        if job is None:
            return
        job.status = JOB_STATUS_FAILED
        job.stage = STAGE_FAILED
        job.progress = DEFAULT_PROGRESS_BY_STAGE[STAGE_FAILED]
        job.error_message = message
        self.db.commit()

    def requeue_stuck(self, older_than: timedelta, max_attempts: int, failure_message: str) -> StuckJobReport:
        """Re-queue jobs left in "processing" by a crashed worker; fail the ones
        that have already used up their attempts (poison jobs)."""
        report = StuckJobReport()
        cutoff = utcnow() - older_than
        stuck = self.db.query(Job).filter(Job.status == JOB_STATUS_PROCESSING, Job.updated_at < cutoff).all()
        for job in stuck:
            if (job.attempts or 0) >= max_attempts:
                job.status, job.stage = JOB_STATUS_FAILED, STAGE_FAILED
                job.progress = DEFAULT_PROGRESS_BY_STAGE[STAGE_FAILED]
                job.error_message = failure_message
                report.failed.append(job.id)
            else:
                job.status, job.stage = JOB_STATUS_QUEUED, STAGE_UPLOADING
                job.progress = 0
                job.error_message = None
                report.requeued.append(job.id)
        self.db.commit()
        return report

    def queued_ids_older_than(self, age: timedelta) -> List[str]:
        cutoff = utcnow() - age
        rows = self.db.query(Job.id).filter(Job.status == JOB_STATUS_QUEUED, Job.updated_at < cutoff).all()
        return [row[0] for row in rows]
