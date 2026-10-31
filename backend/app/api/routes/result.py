from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.api.deps import get_db, get_job
from app.core.config import settings
from app.core.constants import JOB_STATUS_COMPLETED, JOB_STATUS_FAILED
from app.core.logging import get_logger
from app.core.security import api_key_auth
from app.models.job import Job
from app.models.result import Result
from app.models.schemas import ResultResponse
from app.services.cache import get_cached_result, set_cached_result
from app.services.rate_limiter import rate_limit
from app.services.result_sanitizer import sanitize_result

logger = get_logger(__name__)
router = APIRouter()


@router.get(
    "/result/{job_id}",
    response_model=ResultResponse,
    responses={202: {"description": "Still processing"}},
    dependencies=[Depends(api_key_auth)],
)
def get_result(request: Request, job: Job = Depends(get_job), db: Session = Depends(get_db)):
    rate_limit(request, bucket="result", limit=settings.RATE_LIMIT_POLL_PER_MINUTE)

    if job.status == JOB_STATUS_FAILED:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=job.error_message or "We couldn't analyse this document. Please try uploading it again.",
        )
    if job.status != JOB_STATUS_COMPLETED:
        return JSONResponse(
            status_code=status.HTTP_202_ACCEPTED,
            content={"detail": f"Job not completed yet (current status: {job.status})"},
        )

    payload = get_cached_result(job.id)
    if payload is None:
        row = db.query(Result).filter(Result.job_id == job.id).first()
        if row is None:
            logger.error("Completed job %s has no stored result", job.id)
            raise HTTPException(status_code=500, detail="Result not found for completed job")
        payload = row.result_json
        set_cached_result(job.id, payload, ttl_sec=settings.REDIS_RESULT_TTL_SECONDS)

    return ResultResponse.model_validate(sanitize_result(payload))
