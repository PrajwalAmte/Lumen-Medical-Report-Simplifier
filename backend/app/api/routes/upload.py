import os
import tempfile
import uuid

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.core.constants import DEFAULT_PROGRESS_BY_STAGE, JOB_STATUS_QUEUED, STAGE_UPLOADING
from app.core.logging import get_logger
from app.core.security import api_key_auth, validate_upload
from app.models.job import Job
from app.models.schemas import UploadResponse
from app.services.queue import push_job
from app.services.rate_limiter import rate_limit
from app.services.storage import upload_file

logger = get_logger(__name__)
router = APIRouter()

ESTIMATED_PROCESSING_SEC = 40


@router.post("/upload", response_model=UploadResponse, dependencies=[Depends(api_key_auth)])
async def upload_document(
    request: Request,
    file: UploadFile = File(...),
    locale: str = "en-IN",
    context: str = "auto",
    db: Session = Depends(get_db),
):
    """Validate, store and queue an uploaded medical document."""
    rate_limit(request, bucket="upload")
    content = await file.read()
    ext = validate_upload(file, content)

    job_id = f"job_{uuid.uuid4().hex}"
    storage_key = f"uploads/{job_id}{ext}"
    try:
        _store(content, storage_key)
    except Exception:
        logger.exception("Failed to store upload for job %s", job_id)
        raise HTTPException(status_code=500, detail="We couldn't save your file. Please try again.")

    job = Job(
        id=job_id,
        file_path=storage_key,
        locale=locale,
        context=context,
        status=JOB_STATUS_QUEUED,
        stage=STAGE_UPLOADING,
        progress=DEFAULT_PROGRESS_BY_STAGE[STAGE_UPLOADING],
    )
    db.add(job)
    db.commit()

    if not push_job(job_id):
        logger.warning("Failed to queue job %s; the worker's DB poll will pick it up", job_id)

    return UploadResponse(
        job_id=job_id,
        status=job.status,
        message="File uploaded successfully. Processing has started.",
        estimated_time_sec=ESTIMATED_PROCESSING_SEC,
    )


def _store(content: bytes, storage_key: str) -> None:
    with tempfile.TemporaryDirectory() as tmp_dir:
        path = os.path.join(tmp_dir, "upload")
        with open(path, "wb") as fh:
            fh.write(content)
        upload_file(path, storage_key)
