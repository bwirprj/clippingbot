from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, HttpUrl


class JobCreate(BaseModel):
    youtube_url: HttpUrl


class ViralityMetricsRead(BaseModel):
    hook_strength: int = 0
    emotional_intensity: int = 0
    retention_tension: int = 0
    story_momentum: int = 0
    controversy_score: int = 0
    relatability: int = 0
    information_density: int = 0
    quoteability: int = 0


class MetricEvidenceRead(BaseModel):
    hook: str | None = None
    emotion: str | None = None
    retention: str | None = None
    story: str | None = None
    controversy: str | None = None
    relatability: str | None = None
    density: str | None = None
    quote: str | None = None


class CandidateRiskFlagsRead(BaseModel):
    needs_context: bool = False
    weak_opening: bool = False
    excessive_filler: bool = False
    repetitive: bool = False
    sensitive_claim: bool = False


class SocialCopyRead(BaseModel):
    tiktok_caption: str = ""
    youtube_shorts_title: str = ""
    youtube_shorts_description: str = ""
    tiktok_hashtags: list[str] = Field(default_factory=list)
    youtube_hashtags: list[str] = Field(default_factory=list)
    seo_keywords: list[str] = Field(default_factory=list)


class ClipRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    job_id: str
    start_time: float
    end_time: float
    duration: float
    virality_score: int
    hook_strength: int
    emotional_intensity: int
    retention_tension: int
    story_momentum: int
    controversy_score: int
    relatability: int
    information_density: int
    quoteability: int
    metrics: ViralityMetricsRead
    evidence: MetricEvidenceRead = Field(default_factory=MetricEvidenceRead)
    risk_flags: CandidateRiskFlagsRead = Field(default_factory=CandidateRiskFlagsRead)
    social_copy: SocialCopyRead = Field(default_factory=SocialCopyRead)
    scoring_version: str | None
    source_window_id: str | None
    title: str
    reason: str
    transcript_preview: str | None
    approved: bool
    status: str
    render_progress: int = 0
    render_queued_at: datetime | None
    render_started_at: datetime | None
    render_completed_at: datetime | None
    final_video_path: str | None
    telegram_sent: bool
    error_message: str | None
    created_at: datetime
    updated_at: datetime


class JobRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    youtube_url: str
    title: str | None
    status: str
    raw_video_path: str | None
    subtitle_path: str | None
    error_message: str | None
    deleted_at: datetime | None
    status_before_delete: str | None
    created_at: datetime
    updated_at: datetime
    clips: list[ClipRead] = Field(default_factory=list)


class StorageUsage(BaseModel):
    raw_bytes: int
    temp_bytes: int
    final_bytes: int
    logs_bytes: int
    total_bytes: int


class SystemActionResult(BaseModel):
    ok: bool
    message: str
    raw_deleted: int = 0
    temp_deleted: int = 0
    final_deleted: int = 0
    scheduled: bool = False


class ClipBatchRenderRequest(BaseModel):
    clip_ids: list[str] = Field(min_length=1, max_length=50)


class ClipBatchRenderSkipped(BaseModel):
    id: str
    reason: str


class ClipBatchRenderResult(BaseModel):
    queued: list[ClipRead] = Field(default_factory=list)
    skipped: list[ClipBatchRenderSkipped] = Field(default_factory=list)
