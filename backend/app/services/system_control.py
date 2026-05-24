import shlex
import subprocess
from pathlib import Path

from app.config import PROJECT_ROOT
from app.services.storage import ensure_storage_layout, logs_dir


def schedule_bot_restart() -> dict[str, str | bool]:
    ensure_storage_layout()
    log_path = logs_dir() / "restart.log"
    script = restart_script(PROJECT_ROOT)
    with log_path.open("ab") as log_file:
        subprocess.Popen(
            ["/bin/bash", "-lc", script],
            cwd=PROJECT_ROOT,
            stdin=subprocess.DEVNULL,
            stdout=log_file,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    return {
        "scheduled": True,
        "message": "Backend and workers restart has been scheduled.",
        "log_path": str(log_path),
    }


def restart_script(project_root: Path) -> str:
    root = shlex.quote(str(project_root))
    backend_script = shlex.quote(str(project_root / "scripts" / "start_backend.sh"))
    download_script = shlex.quote(str(project_root / "scripts" / "start_worker_download.sh"))
    analysis_script = shlex.quote(str(project_root / "scripts" / "start_worker_analysis.sh"))
    render_script = shlex.quote(str(project_root / "scripts" / "start_worker_render.sh"))
    return f"""
sleep 0.5
set +e
cd {root}
for pattern in \\
  "celery -A app.celery_app.celery_app worker -Q download_queue" \\
  "celery -A app.celery_app.celery_app worker -Q analysis_queue" \\
  "celery -A app.celery_app.celery_app worker -Q render_queue"; do
  pgrep -f "$pattern" | while read -r pid; do
    if [ -n "$pid" ] && [ "$pid" != "$$" ]; then
      kill "$pid" 2>/dev/null || true
    fi
  done
done
if command -v launchctl >/dev/null 2>&1; then
  launchctl remove com.clippingbot.download 2>/dev/null || true
  launchctl remove com.clippingbot.analysis 2>/dev/null || true
  launchctl remove com.clippingbot.render 2>/dev/null || true
  launchctl remove com.clippingbot.backend 2>/dev/null || true
  sleep 0.8
  launchctl submit -l com.clippingbot.backend -- /bin/bash {backend_script}
  launchctl submit -l com.clippingbot.download -- /bin/bash {download_script}
  launchctl submit -l com.clippingbot.analysis -- /bin/bash {analysis_script}
  launchctl submit -l com.clippingbot.render -- /bin/bash {render_script}
else
  nohup /bin/bash {backend_script} >/tmp/clippingbot-backend.log 2>&1 &
  nohup /bin/bash {download_script} >/tmp/clippingbot-download.log 2>&1 &
  nohup /bin/bash {analysis_script} >/tmp/clippingbot-analysis.log 2>&1 &
  nohup /bin/bash {render_script} >/tmp/clippingbot-render.log 2>&1 &
fi
""".strip()
