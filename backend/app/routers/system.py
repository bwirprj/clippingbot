from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app import schemas
from app.database import get_db
from app.services.activity_log import log_event
from app.services.cleanup import reset_media_storage
from app.services.system_control import schedule_bot_restart


router = APIRouter()


@router.post("/reset", response_model=schemas.SystemActionResult)
def reset_media(db: Session = Depends(get_db)) -> schemas.SystemActionResult:
    result = reset_media_storage(db)
    log_event("Media storage reset from dashboard", stage="system", extra=result)
    return schemas.SystemActionResult(
        ok=True,
        message="Raw, temp, and final media files were deleted permanently.",
        **result,
    )


@router.post("/restart", response_model=schemas.SystemActionResult)
def restart_bot() -> schemas.SystemActionResult:
    result = schedule_bot_restart()
    log_event("Bot restart requested from dashboard", stage="system", extra=result)
    return schemas.SystemActionResult(
        ok=True,
        message="Backend and workers restart has been scheduled.",
        scheduled=bool(result["scheduled"]),
    )
