from app.services.downloader import (
    build_ytdlp_common_options,
    find_subtitle,
    infer_original_caption_language,
    parse_cookies_from_browser,
    parse_csv_setting,
    subtitle_language_candidates,
)


def test_parse_cookies_from_browser_accepts_browser_name() -> None:
    assert parse_cookies_from_browser("chrome") == ("chrome", None, None, None)


def test_parse_cookies_from_browser_accepts_profile_and_keyring() -> None:
    assert parse_cookies_from_browser("chrome+keychain:Profile 1") == (
        "chrome",
        "Profile 1",
        "KEYCHAIN",
        None,
    )


def test_parse_csv_setting_trims_empty_items() -> None:
    assert parse_csv_setting("ejs:github, ejs:npm, ") == ["ejs:github", "ejs:npm"]


def test_subtitle_language_candidates_follow_video_language() -> None:
    info = {
        "language": "en",
        "automatic_captions": {
            "id": [{"url": "https://youtube.test/timedtext?lang=en&tlang=id", "name": "Indonesian"}],
            "en": [{"url": "https://youtube.test/timedtext?lang=en", "name": "English"}],
        },
    }

    assert subtitle_language_candidates(info) == ["en-orig", "en"]


def test_subtitle_language_candidates_follow_indonesian_language() -> None:
    assert subtitle_language_candidates({"language": "id-ID"}) == ["id-orig", "id"]


def test_infer_original_caption_language_ignores_translations() -> None:
    info = {
        "automatic_captions": {
            "en": [{"url": "https://youtube.test/timedtext?lang=id&tlang=en", "name": "English"}],
            "id": [{"url": "https://youtube.test/timedtext?lang=id", "name": "Indonesian (Original)"}],
        }
    }

    assert infer_original_caption_language(info) == "id"


def test_find_subtitle_respects_preferred_language(tmp_path) -> None:
    (tmp_path / "video.id.vtt").write_text("WEBVTT\n", encoding="utf-8")
    english = tmp_path / "video.en.vtt"
    english.write_text("WEBVTT\n", encoding="utf-8")

    assert find_subtitle(tmp_path, ["en-orig", "en"]) == english


def test_common_options_include_detected_ffmpeg(monkeypatch) -> None:
    ffmpeg_path = "/tmp/test-ffmpeg"

    monkeypatch.setattr("app.services.downloader.shutil.which", lambda binary: ffmpeg_path if binary == "ffmpeg" else None)
    monkeypatch.setattr("app.services.downloader.Path.exists", lambda path: str(path) == ffmpeg_path)
    monkeypatch.setattr("app.services.downloader.Path.is_file", lambda path: str(path) == ffmpeg_path)
    monkeypatch.setattr("app.services.downloader.os.access", lambda path, mode: str(path) == ffmpeg_path)

    assert build_ytdlp_common_options()["ffmpeg_location"] == ffmpeg_path
