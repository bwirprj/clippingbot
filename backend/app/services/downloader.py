import json
import os
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import yt_dlp
from yt_dlp.utils import DownloadError

from app.config import PROJECT_ROOT, get_settings
from app.services.activity_log import log_event
from app.services.storage import ensure_storage_layout, job_raw_dir


COOKIES_FROM_BROWSER_RE = re.compile(
    r"""(?x)
    (?P<name>[^+:]+)
    (?:\s*\+\s*(?P<keyring>[^:]+))?
    (?:\s*:\s*(?!:)(?P<profile>.+?))?
    (?:\s*::\s*(?P<container>.+))?
    """
)
SUPPORTED_SPEAKER_LANGUAGES = ("en", "id")


@dataclass(frozen=True)
class DownloadResult:
    title: str | None
    video_path: Path
    subtitle_path: Path
    metadata_path: Path


def download_video_and_subtitles(job_id: str, youtube_url: str) -> DownloadResult:
    ensure_storage_layout()
    output_dir = job_raw_dir(job_id)
    output_dir.mkdir(parents=True, exist_ok=True)
    progress_hook = build_progress_hook(job_id)
    settings = get_settings()
    common_options = build_ytdlp_common_options()

    video_opts = {
        "outtmpl": str(output_dir / "video.%(ext)s"),
        "format": settings.ytdlp_format,
        "merge_output_format": "mp4",
        "writesubtitles": False,
        "writeautomaticsub": False,
        "noplaylist": True,
        "quiet": True,
        "no_warnings": False,
        "progress_hooks": [progress_hook],
        **common_options,
    }

    log_ytdlp_common_options(job_id, common_options, settings.ytdlp_format)
    log_event("yt-dlp started video download", stage="download", job_id=job_id)
    with yt_dlp.YoutubeDL(video_opts) as ydl:
        info = ydl.extract_info(youtube_url, download=True)
    log_event("yt-dlp finished video download", stage="download", job_id=job_id)

    metadata_path = output_dir / "metadata.json"
    metadata_path.write_text(json.dumps(sanitize_metadata(info), indent=2), encoding="utf-8")

    video_path = find_video(output_dir)
    subtitle_languages = subtitle_language_candidates(info)
    log_event(
        f"Subtitle language selected from source audio ({', '.join(subtitle_languages)})",
        stage="download",
        job_id=job_id,
        extra={"source_language": source_language(info), "subtitle_languages": subtitle_languages},
    )
    subtitle_path = find_subtitle(output_dir, subtitle_languages) or download_best_subtitle(
        job_id,
        youtube_url,
        output_dir,
        subtitle_languages,
    )
    if not subtitle_path:
        log_event("No subtitle VTT found after download", level="error", stage="download", job_id=job_id)
        raise FileNotFoundError(
            "Subtitle VTT was not downloaded. Add Whisper fallback later or choose a video with captions."
        )

    return DownloadResult(
        title=info.get("title"),
        video_path=video_path,
        subtitle_path=subtitle_path,
        metadata_path=metadata_path,
    )


def download_best_subtitle(
    job_id: str,
    youtube_url: str,
    output_dir: Path,
    languages: list[str],
) -> Path | None:
    common_options = build_ytdlp_common_options()
    for language in languages:
        if subtitle := find_subtitle(output_dir, [language]):
            log_event(f"Subtitle already available ({language})", stage="download", job_id=job_id)
            return subtitle

        subtitle_opts = {
            "outtmpl": str(output_dir / "video.%(ext)s"),
            "skip_download": True,
            "writesubtitles": True,
            "writeautomaticsub": True,
            "subtitleslangs": [language],
            "subtitlesformat": "vtt",
            "noplaylist": True,
            "quiet": True,
            "no_warnings": False,
            **common_options,
        }
        try:
            log_event(f"yt-dlp started subtitle download ({language})", stage="download", job_id=job_id)
            with yt_dlp.YoutubeDL(subtitle_opts) as ydl:
                ydl.extract_info(youtube_url, download=True)
        except DownloadError as exc:
            log_event(
                f"Subtitle download failed for {language}: {exc}",
                level="warning",
                stage="download",
                job_id=job_id,
            )
            continue

        subtitle = find_subtitle(output_dir, [language])
        if subtitle:
            log_event(f"Subtitle downloaded ({language})", stage="download", job_id=job_id)
            return subtitle
    return None


def build_ytdlp_common_options() -> dict[str, object]:
    options: dict[str, object] = {}
    options.update(build_cookie_options())
    options.update(build_js_challenge_options())
    if ffmpeg_location := ytdlp_ffmpeg_location():
        options["ffmpeg_location"] = ffmpeg_location
    return options


def ytdlp_ffmpeg_location() -> str | None:
    for candidate in [
        "/opt/homebrew/bin/ffmpeg",
        "/usr/local/bin/ffmpeg",
        shutil.which("ffmpeg") or "",
    ]:
        if not candidate:
            continue
        path = Path(candidate)
        if path.exists() and path.is_file() and os.access(path, os.X_OK):
            return str(path)
    return None


def build_cookie_options() -> dict[str, object]:
    settings = get_settings()
    options: dict[str, object] = {}

    browser_spec = (settings.ytdlp_cookies_from_browser or "").strip()
    if browser_spec:
        options["cookiesfrombrowser"] = parse_cookies_from_browser(browser_spec)

    cookie_file = (settings.ytdlp_cookie_file or "").strip()
    if cookie_file:
        cookie_path = Path(cookie_file).expanduser()
        if not cookie_path.is_absolute():
            cookie_path = PROJECT_ROOT / cookie_path
        options["cookiefile"] = str(cookie_path)

    return options


def build_js_challenge_options() -> dict[str, object]:
    settings = get_settings()
    options: dict[str, object] = {}

    runtime = (settings.ytdlp_js_runtime or "").strip().lower()
    if runtime:
        runtime_config: dict[str, str] = {}
        configured_path = (settings.ytdlp_js_runtime_path or "").strip()
        if configured_path:
            runtime_config["path"] = str(Path(configured_path).expanduser())
        elif detected_path := shutil.which(runtime):
            runtime_config["path"] = detected_path
        options["js_runtimes"] = {runtime: runtime_config}

    remote_components = parse_csv_setting(settings.ytdlp_remote_components)
    if remote_components:
        options["remote_components"] = set(remote_components)

    return options


def parse_cookies_from_browser(browser_spec: str) -> tuple[str, str | None, str | None, str | None]:
    match = COOKIES_FROM_BROWSER_RE.fullmatch(browser_spec.strip())
    if not match:
        raise ValueError(f"Invalid YTDLP_COOKIES_FROM_BROWSER value: {browser_spec}")

    browser_name, keyring, profile, container = match.group("name", "keyring", "profile", "container")
    return (
        browser_name.strip().lower(),
        profile.strip() if profile else None,
        keyring.strip().upper() if keyring else None,
        container.strip() if container else None,
    )


def parse_csv_setting(value: str | None) -> list[str]:
    return [item.strip() for item in (value or "").split(",") if item.strip()]


def subtitle_language_candidates(info: dict) -> list[str]:
    detected_language = source_language(info) or infer_original_caption_language(info)
    if detected_language:
        return language_variants(detected_language)

    # Last resort when YouTube does not disclose source language. Prefer English
    # first to avoid pulling Indonesian auto-translations for English videos.
    return ["en-orig", "en", "id-orig", "id"]


def source_language(info: dict) -> str | None:
    for key in ("language", "original_language", "audio_language", "default_audio_language"):
        language = normalize_language_code(info.get(key))
        if language in SUPPORTED_SPEAKER_LANGUAGES:
            return language
    return None


def infer_original_caption_language(info: dict) -> str | None:
    caption_groups = [info.get("subtitles") or {}, info.get("automatic_captions") or {}]
    for captions in caption_groups:
        for raw_language, entries in captions.items():
            language = normalize_language_code(raw_language)
            if language not in SUPPORTED_SPEAKER_LANGUAGES:
                continue
            if any(is_original_caption_entry(entry) for entry in entries or []):
                return language
    return None


def is_original_caption_entry(entry: dict) -> bool:
    name = str(entry.get("name") or "").lower()
    if "original" in name:
        return True

    url = str(entry.get("url") or "")
    if not url:
        return False
    query = parse_qs(urlparse(url).query)
    return "lang" in query and "tlang" not in query


def language_variants(language: str) -> list[str]:
    language = normalize_language_code(language)
    if language not in SUPPORTED_SPEAKER_LANGUAGES:
        return []
    return [f"{language}-orig", language]


def normalize_language_code(value: object) -> str | None:
    if not value:
        return None
    language = str(value).strip().lower().replace("_", "-")
    if not language:
        return None
    if language in {"ind", "in", "indonesian", "bahasa indonesia"}:
        return "id"
    if language in {"eng", "english"}:
        return "en"
    base = language.split("-", 1)[0]
    if base == "in":
        return "id"
    return base


def log_ytdlp_common_options(job_id: str, options: dict[str, object], format_selector: str) -> None:
    log_event(
        "yt-dlp format selector configured",
        stage="download",
        job_id=job_id,
        extra={"format": format_selector},
    )
    log_cookie_options(job_id, options)
    log_js_challenge_options(job_id, options)


def log_cookie_options(job_id: str, cookie_options: dict[str, object]) -> None:
    if not cookie_options:
        log_event("yt-dlp cookies disabled", stage="download", job_id=job_id)
        return

    sources = []
    browser_spec = cookie_options.get("cookiesfrombrowser")
    if isinstance(browser_spec, tuple):
        sources.append(f"browser:{browser_spec[0]}")
    if cookie_options.get("cookiefile"):
        sources.append("cookie_file")

    log_event(
        f"yt-dlp cookies enabled ({', '.join(sources)})",
        stage="download",
        job_id=job_id,
        extra={
            "cookies_from_browser": bool(browser_spec),
            "cookie_file_configured": bool(cookie_options.get("cookiefile")),
        },
    )


def log_js_challenge_options(job_id: str, options: dict[str, object]) -> None:
    js_runtimes = options.get("js_runtimes")
    remote_components = sorted(options.get("remote_components") or [])
    if not js_runtimes:
        log_event("yt-dlp JS challenge solver disabled", stage="download", job_id=job_id)
        return

    runtime_names = ", ".join(sorted(js_runtimes.keys())) if isinstance(js_runtimes, dict) else "configured"
    remote_label = ", ".join(remote_components) if remote_components else "none"
    log_event(
        f"yt-dlp JS challenge solver enabled ({runtime_names}; remote:{remote_label})",
        stage="download",
        job_id=job_id,
        extra={
            "js_runtimes": sorted(js_runtimes.keys()) if isinstance(js_runtimes, dict) else [],
            "remote_components": remote_components,
        },
    )


def build_progress_hook(job_id: str):
    last_bucket = {"value": -1}

    def progress_hook(data: dict) -> None:
        status = data.get("status")
        if status == "finished":
            log_event("yt-dlp media file downloaded, post-processing started", stage="download", job_id=job_id)
            return
        if status != "downloading":
            return

        total = data.get("total_bytes") or data.get("total_bytes_estimate")
        downloaded = data.get("downloaded_bytes")
        if not total or not downloaded:
            return
        percent = int(downloaded / total * 100)
        bucket = percent // 10 * 10
        if bucket <= last_bucket["value"]:
            return
        last_bucket["value"] = bucket
        log_event(
            f"yt-dlp download progress {bucket}%",
            stage="download",
            job_id=job_id,
            extra={"percent": bucket},
        )

    return progress_hook


def sanitize_metadata(info: dict) -> dict:
    allowed_keys = {
        "id",
        "title",
        "webpage_url",
        "duration",
        "uploader",
        "upload_date",
        "description",
        "language",
        "original_language",
        "audio_language",
        "default_audio_language",
    }
    return {key: info.get(key) for key in allowed_keys if key in info}


def find_video(output_dir: Path) -> Path:
    candidates = sorted(
        [
            path
            for path in output_dir.iterdir()
            if path.is_file() and path.suffix.lower() in {".mp4", ".mkv", ".webm", ".mov"}
        ],
        key=lambda path: path.stat().st_size,
        reverse=True,
    )
    if not candidates:
        raise FileNotFoundError(f"No downloaded video found in {output_dir}")
    return candidates[0]


def find_subtitle(output_dir: Path, preferred_languages: list[str] | None = None) -> Path | None:
    subtitles = sorted(output_dir.glob("*.vtt"))
    if not subtitles:
        return None

    if preferred_languages:
        for language in preferred_languages:
            matches = [path for path in subtitles if subtitle_matches_language(path, language)]
            if matches:
                return matches[0]
        return None

    return subtitles[0]


def subtitle_matches_language(path: Path, language: str) -> bool:
    stem = path.name.removesuffix(path.suffix)
    parts = stem.split(".")
    normalized_language = normalize_language_code(language)
    candidates = {language, normalized_language}
    if normalized_language:
        candidates.add(f"{normalized_language}-orig")
    return any(part in candidates for part in parts)
