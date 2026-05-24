import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.services.storage import ensure_storage_layout, logs_dir


LOG_FILE_NAME = "events.log"


def log_event(
    message: str,
    *,
    level: str = "info",
    stage: str | None = None,
    job_id: str | None = None,
    clip_id: str | None = None,
    extra: dict[str, Any] | None = None,
) -> None:
    ensure_storage_layout()
    entry = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "level": level,
        "stage": stage,
        "job_id": job_id,
        "clip_id": clip_id,
        "message": message,
        "extra": extra or {},
    }
    with log_path().open("a", encoding="utf-8") as file:
        file.write(json.dumps(entry, ensure_ascii=False) + "\n")


def read_recent_events(limit: int = 200) -> list[dict[str, Any]]:
    path = log_path()
    if not path.exists():
        return []

    lines = tail_lines(path, max(1, min(limit, 1000)))
    events: list[dict[str, Any]] = []
    for line in lines:
        try:
            events.append(json.loads(line))
        except json.JSONDecodeError:
            events.append(
                {
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "level": "warning",
                    "stage": "logs",
                    "job_id": None,
                    "clip_id": None,
                    "message": line,
                    "extra": {},
                }
            )
    return events


def tail_lines(path: Path, limit: int) -> list[str]:
    with path.open("rb") as file:
        file.seek(0, 2)
        end = file.tell()
        block_size = 4096
        data = b""
        while end > 0 and data.count(b"\n") <= limit:
            read_size = min(block_size, end)
            end -= read_size
            file.seek(end)
            data = file.read(read_size) + data
    return [line.decode("utf-8", errors="replace") for line in data.splitlines()[-limit:]]


def log_path() -> Path:
    return logs_dir() / LOG_FILE_NAME

