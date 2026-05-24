from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app import models
from app.database import get_db


router = APIRouter()


@router.get("/{clip_id}")
def export_clip(clip_id: str, db: Session = Depends(get_db)) -> FileResponse:
    clip = db.get(models.Clip, clip_id)
    if not clip:
        raise HTTPException(status_code=404, detail="Clip not found")
    if not clip.final_video_path:
        raise HTTPException(status_code=404, detail="Clip has not been rendered")

    path = Path(clip.final_video_path)
    if not path.exists():
        raise HTTPException(status_code=410, detail="Rendered file has expired or was deleted")

    safe_title = "".join(character for character in clip.title if character.isalnum() or character in " -_")
    return FileResponse(
        path,
        media_type="video/mp4",
        filename=f"{safe_title[:48] or clip.id}.mp4",
    )
