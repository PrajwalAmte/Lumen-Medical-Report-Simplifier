from fastapi import APIRouter, Depends, Request

from app.api.deps import get_job
from app.core.config import settings
from app.core.constants import JOB_STATUS_FAILED
from app.core.security import api_key_auth
from app.models.job import Job
from app.models.schemas import StatusResponse
from app.services.rate_limiter import rate_limit

router = APIRouter()


@router.get("/status/{job_id}", response_model=StatusResponse, dependencies=[Depends(api_key_auth)])
def get_status(request: Request, job: Job = Depends(get_job)):
    rate_limit(request, bucket="status", limit=settings.RATE_LIMIT_POLL_PER_MINUTE)
    return StatusResponse(
        job_id=job.id,
        status=job.status,
        progress=job.progress,
        stage=job.stage,
        updated_at=job.updated_at,
        error_message=job.error_message if job.status == JOB_STATUS_FAILED else None,
    )
