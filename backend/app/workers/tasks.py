from datetime import datetime
from pathlib import Path

from app import models
from app.celery_app import celery_app
from app.database import session_scope
from app.services.activity_log import log_event
from app.services.cleanup import cleanup_expired_files
from app.services.downloader import download_video_and_subtitles
from app.services.minimax import MAX_CLIP_CANDIDATES, analyze_viral_moments
from app.services.renderer import render_vertical_clip
from app.services.subtitle_parser import parse_vtt, transcript_between
from app.services.telegram import send_rendered_video
from app.services.worker_supervisor import (
    analysis_queue_depth,
    ensure_analysis_worker_running,
    is_analysis_worker_running,
)


@celery_app.task(name="app.workers.tasks.download_job")
def download_job(job_id: str) -> dict[str, str]:
    with session_scope() as db:
        job = db.get(models.Job, job_id)
        if not job:
            return {"status": "missing"}
        if job.deleted_at:
            return {"status": "deleted"}
        job.status = "downloading"
        job.error_message = None
        youtube_url = job.youtube_url
        log_event("Download worker picked up job", stage="download", job_id=job_id)

    try:
        result = download_video_and_subtitles(job_id, youtube_url)
    except Exception as exc:
        log_event(str(exc), level="error", stage="download", job_id=job_id)
        with session_scope() as db:
            job = db.get(models.Job, job_id)
            if job:
                job.status = "failed"
                job.error_message = str(exc)
        raise

    with session_scope() as db:
        job = db.get(models.Job, job_id)
        if not job:
            return {"status": "missing"}
        if job.deleted_at:
            log_event("Download completed after job was deleted; skipping analysis queue", stage="download", job_id=job_id)
            return {"status": "deleted"}
        job.title = result.title
        job.raw_video_path = str(result.video_path)
        job.subtitle_path = str(result.subtitle_path)
        job.status = "downloaded"
        log_event("Download completed and metadata saved", stage="download", job_id=job_id)

    worker_started = ensure_analysis_worker_running()
    task = analyze_job.apply_async(args=[job_id], queue="analysis_queue")
    log_event(
        "Analysis task sent to Celery",
        stage="queue",
        job_id=job_id,
        extra={
            "task_id": task.id,
            "worker_auto_started": worker_started,
            "analysis_worker_running": is_analysis_worker_running(),
            "analysis_queue_depth": analysis_queue_depth(),
        },
    )
    return {"status": "downloaded"}


@celery_app.task(name="app.workers.tasks.analyze_job")
def analyze_job(job_id: str) -> dict[str, str | int]:
    with session_scope() as db:
        job = db.get(models.Job, job_id)
        if not job or not job.subtitle_path:
            return {"status": "missing"}
        if job.deleted_at:
            return {"status": "deleted"}
        job.status = "analyzing"
        subtitle_path = job.subtitle_path
        log_event("Analysis worker picked up job", stage="analysis", job_id=job_id)

    try:
        chunks = parse_vtt(Path(subtitle_path))
        log_event("Subtitle parsed", stage="analysis", job_id=job_id, extra={"chunks": len(chunks)})
        candidates = analyze_viral_moments(chunks, job_id=job_id)
        if not candidates:
            raise RuntimeError("No clip candidates were generated from the subtitle.")
    except Exception as exc:
        log_event(str(exc), level="error", stage="analysis", job_id=job_id)
        with session_scope() as db:
            job = db.get(models.Job, job_id)
            if job:
                job.status = "failed"
                job.error_message = str(exc)
        raise

    with session_scope() as db:
        job = db.get(models.Job, job_id)
        if not job:
            return {"status": "missing"}
        if job.deleted_at:
            log_event("Analysis completed after job was deleted; skipping candidate write", stage="analysis", job_id=job_id)
            return {"status": "deleted"}
        db.query(models.Clip).filter(models.Clip.job_id == job_id).delete()
        candidates_to_persist = candidates[:MAX_CLIP_CANDIDATES]
        for candidate in candidates_to_persist:
            db.add(
                models.Clip(
                    job_id=job_id,
                    start_time=candidate.start,
                    end_time=candidate.end,
                    virality_score=candidate.score,
                    hook_strength=candidate.metrics.hook_strength,
                    emotional_intensity=candidate.metrics.emotional_intensity,
                    retention_tension=candidate.metrics.retention_tension,
                    story_momentum=candidate.metrics.story_momentum,
                    controversy_score=candidate.metrics.controversy_score,
                    relatability=candidate.metrics.relatability,
                    information_density=candidate.metrics.information_density,
                    quoteability=candidate.metrics.quoteability,
                    scoring_version=candidate.scoring_version,
                    metrics_json=candidate.metrics_json,
                    evidence_json=candidate.evidence_json,
                    risk_flags_json=candidate.risk_flags_json,
                    social_copy_json=candidate.social_copy_json,
                    source_window_id=candidate.source_window_id,
                    title=candidate.title,
                    reason=candidate.reason,
                    transcript_preview=candidate.transcript_preview,
                    status="candidate",
                )
            )
        job.status = "awaiting_review"
        job.error_message = None
        log_event(
            "Clip candidates ready for review",
            stage="analysis",
            job_id=job_id,
            extra={"clips": len(candidates_to_persist), "max_candidates": MAX_CLIP_CANDIDATES},
        )
        return {"status": "awaiting_review", "clips": len(candidates_to_persist)}


@celery_app.task(name="app.workers.tasks.render_clip")
def render_clip(clip_id: str) -> dict[str, str | bool]:
    with session_scope() as db:
        clip = db.get(models.Clip, clip_id)
        if not clip:
            return {"status": "missing"}
        if clip.job.deleted_at:
            return {"status": "deleted"}
        if not clip.approved:
            return {"status": "not_approved"}
        if clip.status in {"rendered", "delivered"} and clip.final_video_path:
            log_event("Render skipped because clip is already rendered", stage="render", job_id=clip.job_id, clip_id=clip.id)
            clip.render_progress = 100
            if not clip.render_completed_at:
                clip.render_completed_at = datetime.utcnow()
            return {"status": clip.status, "telegram_sent": clip.telegram_sent}
        clip.status = "rendering"
        clip.render_progress = max(clip.render_progress or 0, 1)
        clip.render_started_at = datetime.utcnow()
        clip.render_completed_at = None
        clip.error_message = None
        job = clip.job
        source_video = job.raw_video_path
        subtitle_path = job.subtitle_path
        start_time = clip.start_time
        end_time = clip.end_time
        title = clip.title
        job_id = clip.job_id
        log_event("Render worker picked up clip", stage="render", job_id=job_id, clip_id=clip_id)

    try:
        if not source_video or not subtitle_path:
            raise RuntimeError("Raw video or subtitle has expired. Re-submit the job to render this clip.")
        chunks = parse_vtt(Path(subtitle_path))
        transcript_preview = transcript_between(chunks, start_time, end_time)
        with session_scope() as db:
            clip = db.get(models.Clip, clip_id)
            if clip:
                clip.transcript_preview = transcript_preview
        output_file = render_vertical_clip(
            clip_id=clip_id,
            job_id=job_id,
            source_video=Path(source_video),
            subtitle_chunks=chunks,
            start_time=start_time,
            end_time=end_time,
        )
        log_event("Render progress 100%", stage="render", job_id=job_id, clip_id=clip_id, extra={"percent": 100, "step": "encoded"})
        telegram_sent = send_rendered_video(output_file, caption=f"{title}\nGenerated by AI Viral Video Clipper")
    except Exception as exc:
        log_event(str(exc), level="error", stage="render", job_id=job_id, clip_id=clip_id)
        with session_scope() as db:
            clip = db.get(models.Clip, clip_id)
            if clip:
                clip.status = "render_failed"
                clip.render_completed_at = datetime.utcnow()
                clip.error_message = str(exc)
        raise

    with session_scope() as db:
        clip = db.get(models.Clip, clip_id)
        if not clip:
            return {"status": "missing"}
        clip.final_video_path = str(output_file)
        clip.telegram_sent = telegram_sent
        clip.status = "delivered" if telegram_sent else "rendered"
        clip.render_progress = 100
        clip.render_completed_at = datetime.utcnow()
        log_event("Render completed", stage="render", job_id=clip.job_id, clip_id=clip.id, extra={"telegram_sent": telegram_sent})
        return {"status": clip.status, "telegram_sent": telegram_sent}


@celery_app.task(name="app.workers.tasks.cleanup_storage")
def cleanup_storage() -> dict[str, int]:
    with session_scope() as db:
        result = cleanup_expired_files(db)
        log_event("Cleanup task completed", stage="cleanup", extra=result)
        return result
