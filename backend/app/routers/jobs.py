from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import desc
from sqlalchemy.orm import Session

from app import models, schemas
from app.database import get_db
from app.services.activity_log import log_event
from app.services.cleanup import purge_job_files
from app.services.worker_supervisor import (
    download_queue_depth,
    ensure_download_worker_running,
    is_download_worker_running,
)
from app.workers.tasks import download_job


router = APIRouter()


@router.post("", response_model=schemas.JobRead)
def create_job(payload: schemas.JobCreate, db: Session = Depends(get_db)) -> models.Job:
    job = models.Job(youtube_url=str(payload.youtube_url), status="queued")
    db.add(job)
    db.commit()
    db.refresh(job)
    log_event("Job created and queued for download", stage="queue", job_id=job.id)
    try:
        worker_started = ensure_download_worker_running()
        task = download_job.apply_async(args=[job.id], queue="download_queue")
        log_event(
            "Download task sent to Celery",
            stage="queue",
            job_id=job.id,
            extra={
                "task_id": task.id,
                "worker_auto_started": worker_started,
                "download_worker_running": is_download_worker_running(),
                "download_queue_depth": download_queue_depth(),
            },
        )
    except Exception as exc:
        job.status = "failed"
        job.error_message = (
            "Redis/Celery broker is not reachable. Start Redis and the workers, then submit again."
        )
        db.commit()
        db.refresh(job)
        log_event(str(exc), level="error", stage="queue", job_id=job.id)
    return job


@router.get("", response_model=list[schemas.JobRead])
def list_jobs(include_deleted: bool = False, only_deleted: bool = False, db: Session = Depends(get_db)) -> list[models.Job]:
    query = db.query(models.Job)
    if only_deleted:
        query = query.filter(models.Job.deleted_at.isnot(None))
    elif not include_deleted:
        query = query.filter(models.Job.deleted_at.is_(None))
    return query.order_by(desc(models.Job.created_at)).all()


@router.get("/{job_id}", response_model=schemas.JobRead)
def get_job(job_id: str, db: Session = Depends(get_db)) -> models.Job:
    job = db.get(models.Job, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return job


@router.delete("/{job_id}", response_model=schemas.JobRead)
def delete_job(job_id: str, db: Session = Depends(get_db)) -> models.Job:
    job = db.get(models.Job, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    purge_result = purge_job_files(job)
    if not job.deleted_at:
        job.status_before_delete = job.status
        job.status = "deleted"
        job.deleted_at = datetime.utcnow()
        log_message = "Job moved to deleted jobs and media files purged"
    else:
        log_message = "Deleted job media files purged"
    db.commit()
    db.refresh(job)
    log_event(log_message, stage="jobs", job_id=job.id, extra=purge_result)
    return job


@router.post("/{job_id}/restore", response_model=schemas.JobRead)
def restore_job(job_id: str, db: Session = Depends(get_db)) -> models.Job:
    job = db.get(models.Job, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    if job.deleted_at:
        restored_status = job.status_before_delete or "awaiting_review"
        job.status = restored_status
        job.status_before_delete = None
        job.deleted_at = None
        db.commit()
        db.refresh(job)
        log_event("Job restored from deleted jobs", stage="jobs", job_id=job.id)
    return job
