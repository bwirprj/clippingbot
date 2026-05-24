from pathlib import Path

import httpx

from app.config import get_settings


settings = get_settings()


def send_rendered_video(video_path: Path, caption: str) -> bool:
    if not settings.telegram_bot_token or not settings.telegram_chat_id:
        return False

    url = f"https://api.telegram.org/bot{settings.telegram_bot_token}/sendVideo"
    with video_path.open("rb") as video:
        response = httpx.post(
            url,
            data={"chat_id": settings.telegram_chat_id, "caption": caption},
            files={"video": (video_path.name, video, "video/mp4")},
            timeout=180,
        )
    response.raise_for_status()
    return True

