from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import asc, desc
from sqlalchemy.orm import Session

from app import models, schemas
from app.config import PROJECT_ROOT
from app.database import get_db
from app.services.activity_log import log_event
from app.services.worker_supervisor import (
    ensure_render_worker_running,
    is_render_worker_running,
    render_queue_depth,
)
from app.workers.tasks import render_clip


router = APIRouter()


@router.post("/batch-render", response_model=schemas.ClipBatchRenderResult)
def batch_render_clips(
    payload: schemas.ClipBatchRenderRequest,
    db: Session = Depends(get_db),
) -> dict[str, list]:
    clip_ids = list(dict.fromkeys(payload.clip_ids))
    clips = db.query(models.Clip).filter(models.Clip.id.in_(clip_ids)).all()
    clips_by_id = {clip.id: clip for clip in clips}
    queued: list[models.Clip] = []
    skipped: list[dict[str, str]] = []

    for clip_id in clip_ids:
        clip = clips_by_id.get(clip_id)
        if not clip:
            skipped.append({"id": clip_id, "reason": "Clip not found"})
            continue
        reason = render_queue_blocker(clip)
        if reason:
            skipped.append({"id": clip_id, "reason": reason})
            continue
        mark_clip_render_queued(clip)
        queued.append(clip)

    db.commit()
    for clip in queued:
        db.refresh(clip)

    for clip in queued:
        log_event("Clip batch queued for render", stage="approval", job_id=clip.job_id, clip_id=clip.id)
        queue_render_task(clip, db)

    return {"queued": queued, "skipped": skipped}


@router.get("/{job_id}", response_model=list[schemas.ClipRead])
def list_clips(job_id: str, db: Session = Depends(get_db)) -> list[models.Clip]:
    job = db.get(models.Job, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return (
        db.query(models.Clip)
        .filter(models.Clip.job_id == job_id)
        .order_by(desc(models.Clip.virality_score), asc(models.Clip.start_time))
        .all()
    )


@router.post("/{clip_id}/approve", response_model=schemas.ClipRead)
def approve_clip(clip_id: str, db: Session = Depends(get_db)) -> models.Clip:
    clip = db.get(models.Clip, clip_id)
    if not clip:
        raise HTTPException(status_code=404, detail="Clip not found")
    if clip.job.deleted_at:
        raise HTTPException(status_code=409, detail="Deleted jobs must be restored before approving clips")
    if clip.status in {"rendering", "rendered", "delivered"}:
        return clip
    if not render_source_available(clip):
        raise HTTPException(
            status_code=409,
            detail="Raw video or subtitle has expired. Re-submit the job to render this clip.",
        )

    mark_clip_render_queued(clip)
    db.commit()
    db.refresh(clip)
    log_event("Clip approved and queued for render", stage="approval", job_id=clip.job_id, clip_id=clip.id)
    queue_render_task(clip, db)
    return clip


@router.post("/{clip_id}/rerender", response_model=schemas.ClipRead)
def rerender_clip(clip_id: str, db: Session = Depends(get_db)) -> models.Clip:
    clip = db.get(models.Clip, clip_id)
    if not clip:
        raise HTTPException(status_code=404, detail="Clip not found")
    if clip.job.deleted_at:
        raise HTTPException(status_code=409, detail="Deleted jobs must be restored before re-rendering clips")
    if clip.status in {"render_queued", "rendering"}:
        return clip
    if clip.status not in {"rendered", "delivered", "render_failed", "expired"}:
        raise HTTPException(status_code=409, detail="Only rendered or failed clips can be re-rendered")
    if not render_source_available(clip):
        raise HTTPException(
            status_code=409,
            detail="Raw video or subtitle has expired. Re-submit the job to render this clip.",
        )

    mark_clip_render_queued(clip)
    clip.telegram_sent = False
    db.commit()
    db.refresh(clip)
    log_event("Clip queued for re-render", stage="approval", job_id=clip.job_id, clip_id=clip.id)
    queue_render_task(clip, db)
    return clip


def queue_render_task(clip: models.Clip, db: Session) -> None:
    try:
        worker_started = ensure_render_worker_running()
        task = render_clip.apply_async(args=[clip.id], queue="render_queue")
        log_event(
            "Render task sent to Celery",
            stage="queue",
            job_id=clip.job_id,
            clip_id=clip.id,
            extra={
                "task_id": task.id,
                "worker_auto_started": worker_started,
                "render_worker_running": is_render_worker_running(),
                "render_queue_depth": render_queue_depth(),
            },
        )
    except Exception as exc:
        clip.status = "render_failed"
        clip.error_message = (
            "Redis/Celery broker is not reachable. Start Redis and the render worker, then try again."
        )
        db.commit()
        db.refresh(clip)
        log_event(str(exc), level="error", stage="queue", job_id=clip.job_id, clip_id=clip.id)


def render_queue_blocker(clip: models.Clip) -> str | None:
    if clip.job.deleted_at:
        return "Deleted jobs must be restored before rendering clips"
    if clip.status in {"render_queued", "rendering"}:
        return "Already queued"
    if clip.status in {"rendered", "delivered"}:
        return "Already rendered"
    if not render_source_available(clip):
        return "Raw video or subtitle has expired. Re-submit the job to render this clip."
    return None


def mark_clip_render_queued(clip: models.Clip) -> None:
    clip.approved = True
    clip.status = "render_queued"
    clip.render_progress = 0
    clip.render_queued_at = datetime.utcnow()
    clip.render_started_at = None
    clip.render_completed_at = None
    clip.error_message = None


def render_source_available(clip: models.Clip) -> bool:
    source_video = clip.job.raw_video_path
    subtitle_path = clip.job.subtitle_path
    if not source_video or not subtitle_path:
        return False
    return existing_path(source_video) and existing_path(subtitle_path)


def existing_path(value: str) -> bool:
    path = Path(value)
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    return path.exists()


@router.post("/{clip_id}/reject", response_model=schemas.ClipRead)
def reject_clip(clip_id: str, db: Session = Depends(get_db)) -> models.Clip:
    clip = db.get(models.Clip, clip_id)
    if not clip:
        raise HTTPException(status_code=404, detail="Clip not found")
    if clip.job.deleted_at:
        raise HTTPException(status_code=409, detail="Deleted jobs must be restored before rejecting clips")
    if clip.status in {"rendering", "rendered", "delivered"}:
        raise HTTPException(status_code=409, detail="Rendered clips cannot be rejected")

    clip.approved = False
    clip.status = "rejected"
    db.commit()
    db.refresh(clip)
    log_event("Clip rejected from dashboard", stage="approval", job_id=clip.job_id, clip_id=clip.id)
    return clip
