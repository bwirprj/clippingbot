from pathlib import Path
from shutil import disk_usage

from app.config import get_settings


settings = get_settings()


def ensure_storage_layout() -> None:
    for path in [
        settings.storage_dir,
        raw_dir(),
        temp_dir(),
        final_dir(),
        logs_dir(),
    ]:
        path.mkdir(parents=True, exist_ok=True)


def raw_dir() -> Path:
    return settings.storage_dir / "raw"


def temp_dir() -> Path:
    return settings.storage_dir / "temp"


def final_dir() -> Path:
    return settings.storage_dir / "final"


def logs_dir() -> Path:
    return settings.storage_dir / "logs"


def job_raw_dir(job_id: str) -> Path:
    return raw_dir() / job_id


def clip_temp_dir(clip_id: str) -> Path:
    return temp_dir() / clip_id


def clip_final_dir(clip_id: str) -> Path:
    return final_dir() / clip_id


def directory_size(path: Path) -> int:
    if not path.exists():
        return 0
    return sum(file.stat().st_size for file in path.rglob("*") if file.is_file())


def calculate_storage_usage() -> dict[str, int]:
    ensure_storage_layout()
    raw_bytes = directory_size(raw_dir())
    temp_bytes = directory_size(temp_dir())
    final_bytes = directory_size(final_dir())
    logs_bytes = directory_size(logs_dir())
    return {
        "raw_bytes": raw_bytes,
        "temp_bytes": temp_bytes,
        "final_bytes": final_bytes,
        "logs_bytes": logs_bytes,
        "total_bytes": raw_bytes + temp_bytes + final_bytes + logs_bytes,
    }


def filesystem_free_bytes() -> int:
    ensure_storage_layout()
    return disk_usage(settings.storage_dir).free

