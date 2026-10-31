"""Worker / infrastructure reliability: job claiming, failures, timeouts, storage, rate limiting."""

import asyncio
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, Mock, patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.constants import JOB_STATUS_COMPLETED, JOB_STATUS_FAILED, JOB_STATUS_PROCESSING, JOB_STATUS_QUEUED
from app.core import errors
from app.core.errors import UserFacingError
from app.db.base import Base
from app.models.extraction import PageContent
from app.models.job import Job
from app.models.result import Result
from app.services import pipeline
from app.services.job_store import JobStore
from app.workers import processor


@pytest.fixture
def Session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    S = sessionmaker(bind=engine, autoflush=False)
    with patch.object(processor, "SessionLocal", S):
        yield S


def _add_job(S, job_id="job_1", status=JOB_STATUS_QUEUED, **kw):
    db = S()
    db.add(Job(id=job_id, file_path=f"uploads/{job_id}.pdf", status=status, **kw))
    db.commit()
    db.close()


def _job(S, job_id="job_1"):
    db = S()
    job = db.query(Job).filter(Job.id == job_id).first()
    db.expunge(job)
    db.close()
    return job


PAGE = PageContent(page_num=1, lines=["Hemoglobin 10.8 g/dL 12.0 - 15.5"], raw_text="Hemoglobin 10.8 g/dL 12.0 - 15.5")
LLM_OUT = {
    "disclaimer": "d", "input_summary": {"document_type": "lab_report"},
    "abnormal_values": [], "normal_values": [
        {"test_id": "hemoglobin", "test_name": "Hemoglobin", "value": "10.8", "what_it_means": "fine"}
    ],
    "medicines": [], "overall_summary": "ok", "questions_to_ask_doctor": [], "next_steps": [],
    "confidence_score": 1.0, "_llm_model_used": "m",
}


def _patch_pipeline(extract=None, llm=None):
    return [
        patch.object(processor, "download_file", Mock()),
        patch.object(processor, "set_cached_result", Mock()),
        patch.object(pipeline, "extract_pages", extract or Mock(return_value=[PAGE])),
        patch.object(pipeline, "retrieve_context", Mock(return_value=[])),
        patch.object(pipeline, "generate_explanation_async", llm or AsyncMock(return_value=dict(LLM_OUT))),
    ]


def _run(job_id="job_1", patches=None):
    patches = patches or _patch_pipeline()
    for p in patches:
        p.start()
    try:
        asyncio.run(processor.process_job(job_id))
    finally:
        for p in patches:
            p.stop()


def test_happy_path_result_is_reconciled(Session):
    _add_job(Session)
    _run()
    job = _job(Session)
    assert job.status == JOB_STATUS_COMPLETED and job.attempts == 1
    db = Session()
    result = db.query(Result).filter(Result.job_id == "job_1").one().result_json
    db.close()
    # LLM filed the low Hb as normal; the stored result follows the extraction.
    assert [e["test_name"] for e in result["abnormal_values"]] == ["Hemoglobin"]
    assert result["normal_values"] == []


def test_job_is_claimed_only_once(Session):
    _add_job(Session)
    with Session() as db:
        store = JobStore(db)
        assert store.claim("job_1") is not None
        assert store.claim("job_1") is None   # second consumer loses


def test_already_processing_job_is_not_reprocessed(Session):
    _add_job(Session, status=JOB_STATUS_PROCESSING)
    extract = Mock(return_value=[PAGE])
    _run(patches=_patch_pipeline(extract=extract))
    extract.assert_not_called()


def test_user_facing_error_message_is_stored(Session):
    _add_job(Session)
    _run(patches=_patch_pipeline(extract=Mock(side_effect=UserFacingError("This PDF is password-protected."))))
    job = _job(Session)
    assert job.status == JOB_STATUS_FAILED
    assert job.error_message == "This PDF is password-protected."


def test_internal_error_is_not_leaked(Session):
    _add_job(Session)
    _run(patches=_patch_pipeline(extract=Mock(side_effect=KeyError("secret_internal_key"))))
    job = _job(Session)
    assert job.error_message == errors.GENERIC_FAILURE
    assert "secret" not in job.error_message


def test_empty_ocr_gives_actionable_message(Session):
    _add_job(Session)
    _run(patches=_patch_pipeline(extract=Mock(return_value=[PageContent(1, [], "")])))
    assert "couldn't read any text" in _job(Session).error_message


def test_job_timeout(Session):
    _add_job(Session)

    async def slow(*a, **k):
        await asyncio.sleep(5)

    with patch.object(processor.settings, "JOB_TIMEOUT_SEC", 0.2):
        _run(patches=_patch_pipeline(llm=slow))
    job = _job(Session)
    assert job.status == JOB_STATUS_FAILED
    assert job.error_message == errors.TIMEOUT


def test_stuck_job_requeued_then_failed_after_max_attempts(Session):
    old = datetime.now(timezone.utc) - timedelta(hours=1)
    _add_job(Session, "job_a", status=JOB_STATUS_PROCESSING, attempts=1, updated_at=old)
    _add_job(Session, "job_b", status=JOB_STATUS_PROCESSING, attempts=2, updated_at=old)
    with patch.object(processor, "push_job", Mock(return_value=True)):
        processor.recover_stuck_jobs()
    assert _job(Session, "job_a").status == JOB_STATUS_QUEUED
    b = _job(Session, "job_b")
    assert b.status == JOB_STATUS_FAILED and b.error_message == errors.RETRY_EXHAUSTED


# ---- storage ----

def test_local_storage_roundtrip(tmp_path):
    from app.services import storage
    src = tmp_path / "in.pdf"
    src.write_bytes(b"%PDF-1.4 test")
    with patch.object(storage.settings, "STORAGE_TYPE", "local"), \
         patch.object(storage.settings, "STORAGE_PATH", str(tmp_path / "store")):
        storage.upload_file(str(src), "uploads/job_x.pdf")
        out = tmp_path / "out.pdf"
        storage.download_file("uploads/job_x.pdf", str(out))
        assert out.read_bytes() == b"%PDF-1.4 test"
        storage.delete_file("uploads/job_x.pdf")
        assert not (tmp_path / "store" / "uploads" / "job_x.pdf").exists()
        with pytest.raises(ValueError):
            storage.upload_file(str(src), "../escape.pdf")


# ---- rate limiter ----

def _request(ip="1.2.3.4"):
    req = Mock()
    req.headers = {}
    req.client.host = ip
    return req


def test_rate_limiter_fails_open_when_redis_down():
    from app.services import rate_limiter
    broken = Mock()
    broken.eval.side_effect = ConnectionError("redis down")
    with patch.object(rate_limiter, "get_redis_client", return_value=broken):
        rate_limiter.rate_limit(_request())  # must not raise


def test_rate_limit_buckets_are_separate():
    from app.services import rate_limiter
    r = Mock()
    r.eval.return_value = 1
    with patch.object(rate_limiter, "get_redis_client", return_value=r):
        rate_limiter.rate_limit(_request(), bucket="status", limit=120)
    assert r.eval.call_args[0][2] == "rate:status:1.2.3.4"
