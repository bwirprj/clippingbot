from collections.abc import Generator
from contextlib import contextmanager

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import get_settings


settings = get_settings()
connect_args = {}
if settings.sqlalchemy_database_url.startswith("sqlite"):
    connect_args = {"check_same_thread": False}

engine = create_engine(settings.sqlalchemy_database_url, connect_args=connect_args)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


def init_db() -> None:
    from app import models  # noqa: F401

    Base.metadata.create_all(bind=engine)
    ensure_sqlite_columns()


def ensure_sqlite_columns() -> None:
    if not settings.sqlalchemy_database_url.startswith("sqlite"):
        return

    inspector = inspect(engine)
    table_names = inspector.get_table_names()
    if "jobs" not in table_names:
        return

    job_columns = {column["name"] for column in inspector.get_columns("jobs")}
    statements = []
    if "deleted_at" not in job_columns:
        statements.append("ALTER TABLE jobs ADD COLUMN deleted_at DATETIME")
    if "status_before_delete" not in job_columns:
        statements.append("ALTER TABLE jobs ADD COLUMN status_before_delete VARCHAR")

    if "clips" in table_names:
        clip_columns = {column["name"] for column in inspector.get_columns("clips")}
        if "hook_strength" not in clip_columns:
            statements.append("ALTER TABLE clips ADD COLUMN hook_strength INTEGER DEFAULT 0 NOT NULL")
        if "emotional_intensity" not in clip_columns:
            statements.append("ALTER TABLE clips ADD COLUMN emotional_intensity INTEGER DEFAULT 0 NOT NULL")
        if "retention_tension" not in clip_columns:
            statements.append("ALTER TABLE clips ADD COLUMN retention_tension INTEGER DEFAULT 0 NOT NULL")
        if "story_momentum" not in clip_columns:
            statements.append("ALTER TABLE clips ADD COLUMN story_momentum INTEGER DEFAULT 0 NOT NULL")
        if "controversy_score" not in clip_columns:
            statements.append("ALTER TABLE clips ADD COLUMN controversy_score INTEGER DEFAULT 0 NOT NULL")
        if "relatability" not in clip_columns:
            statements.append("ALTER TABLE clips ADD COLUMN relatability INTEGER DEFAULT 0 NOT NULL")
        if "information_density" not in clip_columns:
            statements.append("ALTER TABLE clips ADD COLUMN information_density INTEGER DEFAULT 0 NOT NULL")
        if "quoteability" not in clip_columns:
            statements.append("ALTER TABLE clips ADD COLUMN quoteability INTEGER DEFAULT 0 NOT NULL")
        if "scoring_version" not in clip_columns:
            statements.append("ALTER TABLE clips ADD COLUMN scoring_version VARCHAR")
        if "metrics_json" not in clip_columns:
            statements.append("ALTER TABLE clips ADD COLUMN metrics_json TEXT")
        if "evidence_json" not in clip_columns:
            statements.append("ALTER TABLE clips ADD COLUMN evidence_json TEXT")
        if "risk_flags_json" not in clip_columns:
            statements.append("ALTER TABLE clips ADD COLUMN risk_flags_json TEXT")
        if "social_copy_json" not in clip_columns:
            statements.append("ALTER TABLE clips ADD COLUMN social_copy_json TEXT")
        if "source_window_id" not in clip_columns:
            statements.append("ALTER TABLE clips ADD COLUMN source_window_id VARCHAR")
        if "render_progress" not in clip_columns:
            statements.append("ALTER TABLE clips ADD COLUMN render_progress INTEGER DEFAULT 0 NOT NULL")
        if "render_queued_at" not in clip_columns:
            statements.append("ALTER TABLE clips ADD COLUMN render_queued_at DATETIME")
        if "render_started_at" not in clip_columns:
            statements.append("ALTER TABLE clips ADD COLUMN render_started_at DATETIME")
        if "render_completed_at" not in clip_columns:
            statements.append("ALTER TABLE clips ADD COLUMN render_completed_at DATETIME")

    if statements:
        with engine.begin() as connection:
            for statement in statements:
                connection.execute(text(statement))


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


@contextmanager
def session_scope() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
