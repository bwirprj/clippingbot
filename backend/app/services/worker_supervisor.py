import os
import subprocess
import sys
import threading
import time
from dataclasses import dataclass

from redis import Redis
from redis.exceptions import RedisError

from app.config import PROJECT_ROOT, get_settings
from app.services.activity_log import log_event
from app.services.storage import ensure_storage_layout, logs_dir


settings = get_settings()
_watchdog_started = False
_watchdog_lock = threading.Lock()


@dataclass(frozen=True)
class WorkerSpec:
    name: str
    queue: str
    node_name: str
    concurrency: int
    log_file_name: str
    auto_start_enabled: bool
    pool: str | None = None


def worker_specs() -> dict[str, WorkerSpec]:
    return {
        "download": WorkerSpec(
            name="download",
            queue="download_queue",
            node_name="download@%h",
            concurrency=settings.download_worker_concurrency,
            log_file_name="download_worker.log",
            auto_start_enabled=settings.auto_start_download_worker,
        ),
        "analysis": WorkerSpec(
            name="analysis",
            queue="analysis_queue",
            node_name="analysis@%h",
            concurrency=settings.analysis_worker_concurrency,
            log_file_name="analysis_worker.log",
            auto_start_enabled=settings.auto_start_analysis_worker,
        ),
        "render": WorkerSpec(
            name="render",
            queue="render_queue",
            node_name="render@%h",
            concurrency=settings.render_worker_concurrency,
            log_file_name="render_worker.log",
            auto_start_enabled=settings.auto_start_render_worker,
            pool="solo",
        ),
    }


def ensure_worker_running(worker_name: str) -> bool:
    spec = worker_specs()[worker_name]
    if not spec.auto_start_enabled:
        return False
    if is_worker_running(spec.queue):
        return False

    ensure_storage_layout()
    log_file = logs_dir() / spec.log_file_name
    env = os.environ.copy()
    backend_path = str(PROJECT_ROOT / "backend")
    env["PYTHONPATH"] = f"{backend_path}:{env['PYTHONPATH']}" if env.get("PYTHONPATH") else backend_path
    command = [
        sys.executable,
        "-m",
        "celery",
        "-A",
        "app.celery_app.celery_app",
        "worker",
        "-Q",
        spec.queue,
        "-n",
        spec.node_name,
        "--concurrency",
        str(spec.concurrency),
        "--loglevel",
        "info",
    ]
    if spec.pool:
        command.extend(["--pool", spec.pool])

    with log_file.open("ab") as log:
        process = subprocess.Popen(
            command,
            cwd=PROJECT_ROOT,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    log_event(
        f"{spec.name.title()} worker auto-started",
        stage="worker",
        extra={"pid": process.pid, "queue": spec.queue},
    )
    return True


def is_worker_running(queue: str) -> bool:
    try:
        process = subprocess.run(
            ["ps", "-axo", "pid=,command="],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return False
    current_pid = os.getpid()
    queue_token = f"-Q {queue}"
    for line in process.stdout.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        pid_text, _, command = stripped.partition(" ")
        try:
            pid = int(pid_text)
        except ValueError:
            continue
        if pid == current_pid:
            continue
        if "celery" in command and "worker" in command and queue_token in command:
            return True
    return False


def queue_depth(queue: str) -> int | None:
    try:
        client = Redis.from_url(settings.redis_url)
        try:
            return int(client.llen(queue))
        finally:
            client.close()
    except RedisError:
        return None


def start_worker_watchdog() -> bool:
    global _watchdog_started
    if settings.worker_watchdog_interval_seconds <= 0:
        return False
    with _watchdog_lock:
        if _watchdog_started:
            return False
        thread = threading.Thread(target=worker_watchdog_loop, name="worker-watchdog", daemon=True)
        thread.start()
        _watchdog_started = True
        log_event(
            "Worker watchdog started",
            stage="worker",
            extra={"interval_seconds": settings.worker_watchdog_interval_seconds},
        )
        return True


def worker_watchdog_loop() -> None:
    while True:
        try:
            ensure_workers_for_pending_queues()
        except Exception as exc:
            log_event(str(exc), level="warning", stage="worker")
        time.sleep(settings.worker_watchdog_interval_seconds)


def ensure_workers_for_pending_queues() -> None:
    for spec in worker_specs().values():
        depth = queue_depth(spec.queue)
        if depth and depth > 0 and not is_worker_running(spec.queue):
            ensure_worker_running(spec.name)


def ensure_download_worker_running() -> bool:
    return ensure_worker_running("download")


def ensure_analysis_worker_running() -> bool:
    return ensure_worker_running("analysis")


def ensure_render_worker_running() -> bool:
    return ensure_worker_running("render")


def is_download_worker_running() -> bool:
    return is_worker_running("download_queue")


def is_analysis_worker_running() -> bool:
    return is_worker_running("analysis_queue")


def is_render_worker_running() -> bool:
    return is_worker_running("render_queue")


def download_queue_depth() -> int | None:
    return queue_depth("download_queue")


def analysis_queue_depth() -> int | None:
    return queue_depth("analysis_queue")


def render_queue_depth() -> int | None:
    return queue_depth("render_queue")
