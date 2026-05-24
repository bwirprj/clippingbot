from functools import lru_cache
from pathlib import Path
from typing import Optional

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


PROJECT_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    """Runtime configuration for the local clipping workstation."""

    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "AI Viral Video Clipper"
    api_host: str = "127.0.0.1"
    api_port: int = 8000
    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000"

    storage_dir: Path = Field(default=PROJECT_ROOT / "storage")
    database_url: Optional[str] = None

    redis_url: str = "redis://localhost:6379/0"
    ytdlp_format: str = "bv*[height<=1080][ext=mp4]+ba[ext=m4a]/bv*[height<=1080]+ba/b[height<=1080]/b"
    ytdlp_cookies_from_browser: Optional[str] = None
    ytdlp_cookie_file: Optional[str] = None
    ytdlp_js_runtime: Optional[str] = "node"
    ytdlp_js_runtime_path: Optional[str] = None
    ytdlp_remote_components: str = "ejs:github"

    minimax_api_key: Optional[str] = None
    minimax_base_url: str = "https://api.minimax.io/v1"
    minimax_model: str = "MiniMax-M2.7"
    minimax_timeout_seconds: int = 300
    minimax_retry_windows: int = 28
    minimax_retry_text_chars: int = 650

    telegram_bot_token: Optional[str] = None
    telegram_chat_id: Optional[str] = None

    ffmpeg_bin: str = "imageio"
    ffprobe_bin: str = "ffprobe"
    ffmpeg_hwaccel: str = ""
    ffmpeg_encoder: str = "h264_videotoolbox"
    ffmpeg_fallback_encoder: str = "libx264"
    output_width: int = 1080
    output_height: int = 1920
    output_fps: int = 30
    output_video_bitrate: str = "8M"
    output_audio_bitrate: str = "192k"
    enable_face_tracking: bool = False
    face_layout_mode: str = "off"
    face_split_min_seconds: float = 2.0
    face_split_min_ratio: float = 0.0
    face_sample_interval_seconds: float = 0.75
    face_detection_timeout_seconds: int = 120
    face_detection_max_samples: int = 45
    face_motion_min_zoom: float = 1.0
    face_motion_max_zoom: float = 1.12
    face_motion_target_face_height_ratio: float = 0.2
    face_motion_target_y_ratio: float = 0.42
    face_motion_smoothing: float = 0.1
    face_motion_switch_confirmation_samples: int = 4

    raw_retention_hours: int = 6
    temp_retention_hours: int = 24
    final_retention_hours: int = 72

    download_worker_concurrency: int = 2
    analysis_worker_concurrency: int = 2
    render_worker_concurrency: int = 1
    auto_start_download_worker: bool = True
    auto_start_analysis_worker: bool = True
    auto_start_render_worker: bool = True
    worker_watchdog_interval_seconds: int = 15

    @property
    def sqlalchemy_database_url(self) -> str:
        if self.database_url:
            return self.database_url
        return f"sqlite:///{self.storage_dir / 'clippingbot.sqlite3'}"

    @property
    def parsed_cors_origins(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
