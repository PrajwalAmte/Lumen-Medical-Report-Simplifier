"""
Async worker: pulls jobs and runs them through the analysis pipeline.

Job sources (both feed the same bounded pool of WORKER_CONCURRENCY slots):
  * Redis BRPOP — the fast path.
  * DB poll every QUEUED_POLL_INTERVAL_SEC — picks up jobs Redis never
    delivered, and re-queues jobs left "processing" by a crashed worker.
Claiming is atomic (JobStore.claim), so a job delivered twice runs once.
"""

import asyncio
import os
import tempfile
import time
from datetime import timedelta

from app.core import errors
from app.core.config import settings
from app.core.constants import JOB_STATUS_COMPLETED
from app.core.logging import get_logger, setup_logging
from app.db.session import SessionLocal
from app.models.job import Job
from app.services.cache import set_cached_result
from app.services.job_store import JobStore
from app.services.pipeline import Analysis, analyse_document
from app.services.queue import pop_job, push_job
from app.services.result_sanitizer import sanitize_result
from app.services.storage import download_file

logger = get_logger(__name__)

# Queued jobs older than this are taken from the DB even if Redis never
# delivered them.  Short is safe because claiming is atomic.
ORPHAN_GRACE = timedelta(seconds=15)


# ---------------------------------------------------------------------------
#  One job
# ---------------------------------------------------------------------------

async def process_job(job_id: str) -> None:
    with SessionLocal() as db:
        store = JobStore(db)
        job = store.claim(job_id)
        if job is None:
            logger.info("Job %s already claimed or not queued — skipping", job_id)
            return
        try:
            await asyncio.wait_for(_run(store, job), timeout=settings.JOB_TIMEOUT_SEC)
        except Exception as exc:
            db.rollback()
            store.fail(job_id, _patient_message(job_id, exc))


async def _run(store: JobStore, job: Job) -> None:
    started = time.monotonic()
    suffix = os.path.splitext(job.file_path)[1]
    with tempfile.TemporaryDirectory() as tmp_dir:
        local_path = os.path.join(tmp_dir, f"document{suffix}")
        await asyncio.to_thread(download_file, job.file_path, local_path)
        analysis = await analyse_document(
            local_path,
            on_stage=lambda stage: store.advance(job, stage),
            default_model=settings.LLM_MODEL_HEAVY,
        )

    processing_time = int(time.monotonic() - started)
    result = _result_document(job, analysis, processing_time)
    store.complete(
        job, result,
        processing_time=processing_time,
        llm_provider=settings.LLM_PROVIDER,
        model=analysis.model,
    )
    set_cached_result(job.id, result, ttl_sec=settings.REDIS_RESULT_TTL_SECONDS)


def _result_document(job: Job, analysis: Analysis, processing_time: int) -> dict:
    return sanitize_result({
        "job_id": job.id,
        "status": JOB_STATUS_COMPLETED,
        **analysis.explanation,
        "metadata": {
            "processing_time_sec": processing_time,
            "ocr_engine": analysis.extraction_tier,
            "llm_provider": settings.LLM_PROVIDER,
            "model": analysis.model,
            "cached": False,
        },
    })


def _patient_message(job_id: str, exc: Exception) -> str:
    """Log the real cause; return what the patient should read."""
    if isinstance(exc, errors.UserFacingError):
        logger.warning("Job %s failed (user-facing): %s", job_id, exc)
        return str(exc)
    if isinstance(exc, asyncio.TimeoutError):
        logger.error("Job %s timed out after %ss", job_id, settings.JOB_TIMEOUT_SEC)
        return errors.TIMEOUT
    logger.exception("Job %s failed", job_id, exc_info=exc)
    return errors.GENERIC_FAILURE


# ---------------------------------------------------------------------------
#  Recovery
# ---------------------------------------------------------------------------

def recover_stuck_jobs() -> int:
    """Re-queue jobs a crashed worker left in "processing"; fail poison jobs."""
    with SessionLocal() as db:
        report = JobStore(db).requeue_stuck(
            older_than=timedelta(minutes=settings.STUCK_JOB_TIMEOUT_MINUTES),
            max_attempts=settings.MAX_JOB_ATTEMPTS,
            failure_message=errors.RETRY_EXHAUSTED,
        )
    for job_id in report.requeued:
        push_job(job_id)  # if Redis is down, the DB poller still finds it
    if report.requeued or report.failed:
        logger.warning("Recovered stuck jobs: requeued=%s failed=%s", report.requeued, report.failed)
    return len(report.requeued) + len(report.failed)


def find_orphaned_jobs() -> list[str]:
    with SessionLocal() as db:
        return JobStore(db).queued_ids_older_than(ORPHAN_GRACE)


# ---------------------------------------------------------------------------
#  Worker loop
# ---------------------------------------------------------------------------

# Strong references to running jobs — the event loop only keeps weak ones.
_running: set[asyncio.Task] = set()


async def _dispatch(slots: asyncio.Semaphore, job_id: str) -> None:
    """Wait for a free slot, then run the job in the background."""
    await slots.acquire()

    async def run() -> None:
        try:
            await process_job(job_id)
        finally:
            slots.release()

    task = asyncio.create_task(run())
    _running.add(task)
    task.add_done_callback(_running.discard)


async def _redis_consumer(slots: asyncio.Semaphore) -> None:
    while True:
        try:
            job_id = await asyncio.to_thread(pop_job)
            if job_id:
                await _dispatch(slots, job_id)
        except Exception:
            logger.exception("Redis consumer error")
            await asyncio.sleep(5)


async def _db_poller(slots: asyncio.Semaphore) -> None:
    while True:
        await asyncio.sleep(settings.QUEUED_POLL_INTERVAL_SEC)
        try:
            await asyncio.to_thread(recover_stuck_jobs)
            for job_id in await asyncio.to_thread(find_orphaned_jobs):
                await _dispatch(slots, job_id)
        except Exception:
            logger.exception("DB poller error")


async def run_worker_async() -> None:
    try:
        await asyncio.to_thread(recover_stuck_jobs)
    except Exception:
        # e.g. the API hasn't applied migrations yet; the DB poller retries.
        logger.exception("Startup recovery failed; will retry on the next poll")
    slots = asyncio.Semaphore(settings.WORKER_CONCURRENCY)
    logger.info(
        "Worker ready (concurrency=%d, db_poll_interval=%ss)",
        settings.WORKER_CONCURRENCY, settings.QUEUED_POLL_INTERVAL_SEC,
    )
    await asyncio.gather(_redis_consumer(slots), _db_poller(slots))


def run_worker() -> None:
    setup_logging()
    asyncio.run(run_worker_async())


if __name__ == "__main__":
    run_worker()
