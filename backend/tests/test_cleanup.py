import os
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from app.services import cleanup


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class FakeDb:
    def __init__(self, clips=None) -> None:
        self.clips = clips or {}

    def get(self, _model, clip_id):
        return self.clips.get(clip_id)


def test_cleanup_expired_temp_dirs_deletes_old_temp_dir(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(cleanup, "settings", SimpleNamespace(storage_dir=tmp_path))
    temp_dir = tmp_path / "temp" / "old-clip"
    temp_dir.mkdir(parents=True)
    (temp_dir / "source_clip.mp4").write_text("temp", encoding="utf-8")
    old_timestamp = (utcnow() - timedelta(hours=25)).timestamp()
    os.utime(temp_dir, (old_timestamp, old_timestamp))

    deleted = cleanup.cleanup_expired_temp_dirs(FakeDb(), utcnow() - timedelta(hours=24))

    assert deleted == 1
    assert not temp_dir.exists()


def test_cleanup_expired_temp_dirs_keeps_rendering_clip(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(cleanup, "settings", SimpleNamespace(storage_dir=tmp_path))
    temp_dir = tmp_path / "temp" / "rendering-clip"
    temp_dir.mkdir(parents=True)
    old_timestamp = (utcnow() - timedelta(hours=25)).timestamp()
    os.utime(temp_dir, (old_timestamp, old_timestamp))
    db = FakeDb({"rendering-clip": SimpleNamespace(status="rendering")})

    deleted = cleanup.cleanup_expired_temp_dirs(db, utcnow() - timedelta(hours=24))

    assert deleted == 0
    assert temp_dir.exists()


def test_purge_job_files_deletes_related_raw_temp_and_final_dirs(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(cleanup, "settings", SimpleNamespace(storage_dir=tmp_path))
    monkeypatch.setattr(cleanup, "job_raw_dir", lambda job_id: tmp_path / "raw" / job_id)
    monkeypatch.setattr(cleanup, "clip_temp_dir", lambda clip_id: tmp_path / "temp" / clip_id)
    monkeypatch.setattr(cleanup, "clip_final_dir", lambda clip_id: tmp_path / "final" / clip_id)

    raw_dir = tmp_path / "raw" / "job-1"
    temp_dir = tmp_path / "temp" / "clip-1"
    final_dir = tmp_path / "final" / "clip-1"
    for path in [raw_dir, temp_dir, final_dir]:
        path.mkdir(parents=True)
        (path / "file.mp4").write_text("data", encoding="utf-8")

    clip = SimpleNamespace(
        id="clip-1",
        status="rendered",
        final_video_path=str(final_dir / "final.mp4"),
        error_message=None,
    )
    job = SimpleNamespace(
        id="job-1",
        raw_video_path=str(raw_dir / "video.mp4"),
        subtitle_path=str(raw_dir / "video.id.vtt"),
        clips=[clip],
    )

    result = cleanup.purge_job_files(job)

    assert result == {"raw_deleted": 1, "temp_deleted": 1, "final_deleted": 1}
    assert not raw_dir.exists()
    assert not temp_dir.exists()
    assert not final_dir.exists()
    assert job.raw_video_path is None
    assert job.subtitle_path is None
    assert clip.final_video_path is None
    assert clip.status == "expired"
