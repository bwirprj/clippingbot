import json
from datetime import datetime
from uuid import uuid4

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


def new_id() -> str:
    return str(uuid4())


class Job(Base):
    __tablename__ = "jobs"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=new_id)
    youtube_url: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String, nullable=False, default="queued")
    raw_video_path: Mapped[str | None] = mapped_column(Text)
    subtitle_path: Mapped[str | None] = mapped_column(Text)
    error_message: Mapped[str | None] = mapped_column(Text)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime)
    status_before_delete: Mapped[str | None] = mapped_column(String)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )

    clips: Mapped[list["Clip"]] = relationship(
        back_populates="job", cascade="all, delete-orphan", lazy="selectin"
    )


class Clip(Base):
    __tablename__ = "clips"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=new_id)
    job_id: Mapped[str] = mapped_column(ForeignKey("jobs.id"), nullable=False)
    start_time: Mapped[float] = mapped_column(Float, nullable=False)
    end_time: Mapped[float] = mapped_column(Float, nullable=False)
    virality_score: Mapped[int] = mapped_column(Integer, nullable=False)
    hook_strength: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    emotional_intensity: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    retention_tension: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    story_momentum: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    controversy_score: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    relatability: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    information_density: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    quoteability: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    scoring_version: Mapped[str | None] = mapped_column(String)
    metrics_json: Mapped[str | None] = mapped_column(Text)
    evidence_json: Mapped[str | None] = mapped_column(Text)
    risk_flags_json: Mapped[str | None] = mapped_column(Text)
    social_copy_json: Mapped[str | None] = mapped_column(Text)
    source_window_id: Mapped[str | None] = mapped_column(String)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    transcript_preview: Mapped[str | None] = mapped_column(Text)
    approved: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    status: Mapped[str] = mapped_column(String, nullable=False, default="candidate")
    render_progress: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    render_queued_at: Mapped[datetime | None] = mapped_column(DateTime)
    render_started_at: Mapped[datetime | None] = mapped_column(DateTime)
    render_completed_at: Mapped[datetime | None] = mapped_column(DateTime)
    final_video_path: Mapped[str | None] = mapped_column(Text)
    telegram_sent: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    error_message: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )

    job: Mapped[Job] = relationship(back_populates="clips")

    @property
    def duration(self) -> float:
        return self.end_time - self.start_time

    @property
    def metrics(self) -> dict[str, int]:
        return {
            "hook_strength": self.hook_strength,
            "emotional_intensity": self.emotional_intensity,
            "retention_tension": self.retention_tension,
            "story_momentum": self.story_momentum,
            "controversy_score": self.controversy_score,
            "relatability": self.relatability,
            "information_density": self.information_density,
            "quoteability": self.quoteability,
        }

    @property
    def evidence(self) -> dict[str, str]:
        parsed = parse_json_object(self.evidence_json)
        return {key: str(value) for key, value in parsed.items()}

    @property
    def risk_flags(self) -> dict[str, bool]:
        parsed = parse_json_object(self.risk_flags_json)
        return {key: bool(value) for key, value in parsed.items()}

    @property
    def social_copy(self) -> dict:
        from app.services.social_copy import social_copy_from_json

        return social_copy_from_json(
            self.social_copy_json,
            title=self.title,
            reason=self.reason,
            transcript_preview=self.transcript_preview or "",
            evidence=self.evidence,
        )


def parse_json_object(value: str | None) -> dict:
    if not value:
        return {}
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError:
        return {}
    return parsed if isinstance(parsed, dict) else {}
