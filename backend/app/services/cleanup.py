from datetime import datetime, timedelta, timezone
from collections.abc import Iterable
from pathlib import Path
from shutil import rmtree

from sqlalchemy.orm import Session

from app import models
from app.config import PROJECT_ROOT, get_settings
from app.services.storage import clip_final_dir, clip_temp_dir, ensure_storage_layout, final_dir, job_raw_dir, raw_dir, temp_dir


settings = get_settings()


def cleanup_expired_files(db: Session) -> dict[str, int]:
    now = datetime.utcnow()
    raw_cutoff = now - timedelta(hours=settings.raw_retention_hours)
    temp_cutoff = now - timedelta(hours=settings.temp_retention_hours)
    final_cutoff = now - timedelta(hours=settings.final_retention_hours)
    raw_deleted = 0
    temp_deleted = 0
    final_deleted = 0

    jobs = db.query(models.Job).filter(models.Job.created_at < raw_cutoff).all()
    for job in jobs:
        if job.raw_video_path:
            raw_dir = Path(job.raw_video_path).parent
            if raw_dir.exists():
                rmtree(raw_dir, ignore_errors=True)
                raw_deleted += 1
            job.raw_video_path = None
            job.subtitle_path = None

    temp_deleted = cleanup_expired_temp_dirs(db, temp_cutoff)

    clips = (
        db.query(models.Clip)
        .filter(models.Clip.created_at < final_cutoff)
        .filter(models.Clip.final_video_path.isnot(None))
        .all()
    )
    for clip in clips:
        if clip.final_video_path:
            final_dir = Path(clip.final_video_path).parent
            if final_dir.exists():
                rmtree(final_dir, ignore_errors=True)
                final_deleted += 1
            clip.final_video_path = None
            if clip.status in {"rendered", "delivered"}:
                clip.status = "expired"

    db.commit()
    return {"raw_deleted": raw_deleted, "temp_deleted": temp_deleted, "final_deleted": final_deleted}


def cleanup_expired_temp_dirs(db: Session, temp_cutoff: datetime) -> int:
    temp_root = settings.storage_dir / "temp"
    if not temp_root.exists():
        return 0

    deleted = 0
    for temp_path in temp_root.iterdir():
        if not temp_path.is_dir():
            continue
        modified_at = datetime.fromtimestamp(temp_path.stat().st_mtime, timezone.utc).replace(tzinfo=None)
        if modified_at >= temp_cutoff:
            continue
        clip = db.get(models.Clip, temp_path.name)
        if clip and clip.status == "rendering":
            continue
        rmtree(temp_path, ignore_errors=True)
        deleted += 1
    return deleted


def purge_job_files(job: models.Job) -> dict[str, int]:
    raw_paths: set[Path] = {job_raw_dir(job.id)}
    if job.raw_video_path:
        raw_paths.add(Path(job.raw_video_path).parent)
    if job.subtitle_path:
        raw_paths.add(Path(job.subtitle_path).parent)

    raw_deleted = delete_storage_dirs(raw_paths, settings.storage_dir / "raw")
    temp_deleted = delete_storage_dirs((clip_temp_dir(clip.id) for clip in job.clips), settings.storage_dir / "temp")

    final_paths: set[Path] = set()
    for clip in job.clips:
        final_paths.add(clip_final_dir(clip.id))
        if clip.final_video_path:
            final_paths.add(Path(clip.final_video_path).parent)
        clip.final_video_path = None
        if clip.status in {"rendered", "delivered"}:
            clip.status = "expired"
        elif clip.status in {"render_queued", "rendering"}:
            clip.status = "render_failed"
            clip.error_message = "Job was deleted and related media files were purged."

    final_deleted = delete_storage_dirs(final_paths, settings.storage_dir / "final")
    job.raw_video_path = None
    job.subtitle_path = None
    return {"raw_deleted": raw_deleted, "temp_deleted": temp_deleted, "final_deleted": final_deleted}


def reset_media_storage(db: Session) -> dict[str, int]:
    raw_deleted = reset_storage_root(raw_dir())
    temp_deleted = reset_storage_root(temp_dir())
    final_deleted = reset_storage_root(final_dir())
    ensure_storage_layout()

    jobs = db.query(models.Job).all()
    for job in jobs:
        job.raw_video_path = None
        job.subtitle_path = None
        if job.deleted_at:
            continue
        if job.status != "deleted":
            job.status = "failed"
            job.error_message = "Media storage was reset from dashboard. Submit the YouTube URL again to generate fresh files."

    clips = db.query(models.Clip).all()
    for clip in clips:
        clip.final_video_path = None
        clip.telegram_sent = False
        if clip.status in {"render_queued", "rendering"}:
            clip.status = "render_failed"
            clip.error_message = "Media storage was reset from dashboard."
        elif clip.status != "rejected":
            clip.status = "expired"
            clip.error_message = "Media storage was reset from dashboard. Re-submit the job to render this clip."

    db.commit()
    return {"raw_deleted": raw_deleted, "temp_deleted": temp_deleted, "final_deleted": final_deleted}


def reset_storage_root(path: Path) -> int:
    resolved_path = resolve_project_path(path)
    if not is_relative_to(resolved_path, resolve_project_path(settings.storage_dir)):
        return 0
    if not resolved_path.exists():
        return 0

    deleted = 0
    for child in resolved_path.iterdir():
        if child.is_dir():
            rmtree(child, ignore_errors=True)
            deleted += 1
        elif child.is_file():
            child.unlink(missing_ok=True)
            deleted += 1
    return deleted


def delete_storage_dirs(paths: Iterable[Path], allowed_root: Path) -> int:
    deleted = 0
    seen: set[Path] = set()
    for path in paths:
        resolved_path = resolve_project_path(path)
        if resolved_path in seen:
            continue
        seen.add(resolved_path)
        if not is_relative_to(resolved_path, resolve_project_path(allowed_root)):
            continue
        if resolved_path.exists() and resolved_path.is_dir():
            rmtree(resolved_path, ignore_errors=True)
            deleted += 1
    return deleted


def resolve_project_path(path: Path) -> Path:
    if path.is_absolute():
        return path.resolve()
    return (PROJECT_ROOT / path).resolve()


def is_relative_to(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
        return True
    except ValueError:
        return False
