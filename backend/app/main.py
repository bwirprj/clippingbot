from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import get_settings
from app.database import init_db
from app.routers import clips, export, jobs, logs, storage, system
from app.services.storage import ensure_storage_layout
from app.services.worker_supervisor import start_worker_watchdog


settings = get_settings()

app = FastAPI(title=settings.app_name)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.parsed_cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
def startup() -> None:
    ensure_storage_layout()
    init_db()
    start_worker_watchdog()


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


app.include_router(jobs.router, prefix="/api/jobs", tags=["jobs"])
app.include_router(clips.router, prefix="/api/clips", tags=["clips"])
app.include_router(export.router, prefix="/api/export", tags=["export"])
app.include_router(logs.router, prefix="/api/logs", tags=["logs"])
app.include_router(storage.router, prefix="/api", tags=["storage"])
app.include_router(system.router, prefix="/api/system", tags=["system"])
