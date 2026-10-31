from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.core.logging import get_logger
from app.core.security import admin_auth
from app.services.job_lifecycle import cleanup_old_jobs

logger = get_logger(__name__)
router = APIRouter(prefix="/admin", dependencies=[Depends(admin_auth)])


@router.post("/cleanup")
def trigger_cleanup(db: Session = Depends(get_db)):
    """Expire old jobs, delete their files and purge long-expired rows now."""
    logger.info("Manual cleanup triggered via API")
    return {"status": "success", "cleanup_result": cleanup_old_jobs(db)}
