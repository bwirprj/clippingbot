from fastapi import APIRouter, Query

from app.services.activity_log import read_recent_events


router = APIRouter()


@router.get("")
def list_logs(limit: int = Query(default=200, ge=1, le=1000)) -> dict[str, list[dict]]:
    return {"events": read_recent_events(limit)}

