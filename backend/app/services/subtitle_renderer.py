import re
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from app.config import get_settings
from app.services.subtitle_parser import SubtitleChunk


settings = get_settings()


@dataclass(frozen=True)
class CaptionOverlay:
    image_path: Path
    start: float
    end: float


@dataclass(frozen=True)
class CaptionOverlayTrack:
    playlist_path: Path
    overlay_count: int
    height: int


def write_png_subtitles(
    chunks: list[SubtitleChunk],
    clip_start: float,
    clip_end: float,
    output_dir: Path,
) -> CaptionOverlayTrack:
    output_dir.mkdir(parents=True, exist_ok=True)
    overlays: list[CaptionOverlay] = []
    font = load_caption_font(74)
    small_font = load_caption_font(64)
    clip_duration = max(0.1, clip_end - clip_start)
    overlay_height = 520

    for index, chunk in enumerate(chunks):
        if chunk.end < clip_start or chunk.start > clip_end:
            continue

        local_start = max(0.0, chunk.start - clip_start)
        local_end = min(clip_end - clip_start, chunk.end - clip_start)
        if local_end - local_start < 0.25:
            continue

        text = normalize_caption_text(chunk.text)
        if not text:
            continue

        image = Image.new("RGBA", (settings.output_width, overlay_height), (0, 0, 0, 0))
        draw = ImageDraw.Draw(image)
        lines = wrap_caption_lines(draw, text, font, max_width=900)
        active_font = font
        if len(lines) > 2:
            lines = wrap_caption_lines(draw, text, small_font, max_width=940)
            active_font = small_font
        lines = lines[:2]

        line_height = int(active_font.size * 1.18)
        block_height = line_height * len(lines) + 34
        box_width = max(draw.textlength(line, font=active_font) for line in lines) + 92
        box_width = min(settings.output_width - 96, int(box_width))
        box_x = (settings.output_width - box_width) // 2
        box_y = 90
        box = [box_x, box_y, box_x + box_width, box_y + block_height]
        draw.rounded_rectangle(box, radius=28, fill=(0, 0, 0, 150))

        text_y = box_y + 18
        for line in lines:
            line_width = draw.textlength(line, font=active_font)
            text_x = (settings.output_width - line_width) / 2
            draw.text(
                (text_x, text_y),
                line,
                font=active_font,
                fill=(255, 255, 255, 255),
                stroke_width=4,
                stroke_fill=(0, 0, 0, 230),
            )
            text_y += line_height

        image_path = output_dir / f"caption_{index:04d}.png"
        image.save(image_path)
        overlays.append(CaptionOverlay(image_path=image_path, start=local_start, end=local_end))

    playlist_path = write_caption_playlist(overlays, output_dir, clip_duration, overlay_height)
    return CaptionOverlayTrack(playlist_path=playlist_path, overlay_count=len(overlays), height=overlay_height)


def write_caption_playlist(
    overlays: list[CaptionOverlay],
    output_dir: Path,
    duration: float,
    overlay_height: int,
) -> Path:
    blank_path = output_dir / "blank.png"
    Image.new("RGBA", (settings.output_width, overlay_height), (0, 0, 0, 0)).save(blank_path)

    segments: list[tuple[Path, float]] = []
    cursor = 0.0
    for overlay in sorted(overlays, key=lambda item: item.start):
        start = max(0.0, overlay.start)
        end = min(duration, overlay.end)
        if end <= cursor:
            continue
        if start > cursor:
            segments.append((blank_path, start - cursor))
            cursor = start
        segments.append((overlay.image_path, end - cursor))
        cursor = end
    if cursor < duration:
        segments.append((blank_path, duration - cursor))
    if not segments:
        segments.append((blank_path, duration))

    playlist_path = output_dir / "captions.ffconcat"
    lines = ["ffconcat version 1.0"]
    for path, segment_duration in segments:
        lines.append(f"file {format_concat_path(path)}")
        lines.append(f"duration {max(0.01, segment_duration):.3f}")
    lines.append(f"file {format_concat_path(segments[-1][0])}")
    playlist_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return playlist_path


def write_ass_subtitles(
    chunks: list[SubtitleChunk],
    clip_start: float,
    clip_end: float,
    output_path: Path,
) -> Path:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    events = []
    for chunk in chunks:
        if chunk.end < clip_start or chunk.start > clip_end:
            continue
        local_start = max(0.0, chunk.start - clip_start)
        local_end = min(clip_end - clip_start, chunk.end - clip_start)
        if local_end <= local_start:
            continue
        events.append(
            "Dialogue: 0,{start},{end},Default,,0,0,0,,{text}".format(
                start=format_ass_time(local_start),
                end=format_ass_time(local_end),
                text=karaoke_text(chunk.text, local_end - local_start),
            )
        )

    ass = ASS_TEMPLATE.format(
        width=settings.output_width,
        height=settings.output_height,
        events="\n".join(events),
    )
    output_path.write_text(ass, encoding="utf-8")
    return output_path


def write_srt_subtitles(
    chunks: list[SubtitleChunk],
    clip_start: float,
    clip_end: float,
    output_path: Path,
) -> Path:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    events = []
    for chunk in chunks:
        if chunk.end < clip_start or chunk.start > clip_end:
            continue
        local_start = max(0.0, chunk.start - clip_start)
        local_end = min(clip_end - clip_start, chunk.end - clip_start)
        if local_end <= local_start:
            continue
        events.append((local_start, local_end, normalize_caption_text(chunk.text)))

    lines: list[str] = []
    for index, (start, end, text) in enumerate(events, start=1):
        lines.extend(
            [
                str(index),
                f"{format_srt_time(start)} --> {format_srt_time(end)}",
                text,
                "",
            ]
        )
    output_path.write_text("\n".join(lines), encoding="utf-8")
    return output_path


def karaoke_text(text: str, duration: float) -> str:
    words = re.findall(r"\S+", text)
    if not words:
        return escape_ass(text)
    centiseconds = max(1, int(duration * 100 / len(words)))
    highlighted_words = [f"{{\\k{centiseconds}}}{escape_ass(word)}" for word in words]
    return " ".join(highlighted_words)


def format_ass_time(seconds: float) -> str:
    seconds = max(0.0, seconds)
    hours = int(seconds // 3600)
    minutes = int((seconds % 3600) // 60)
    remainder = seconds % 60
    return f"{hours}:{minutes:02d}:{remainder:05.2f}"


def format_srt_time(seconds: float) -> str:
    seconds = max(0.0, seconds)
    hours = int(seconds // 3600)
    minutes = int((seconds % 3600) // 60)
    whole_seconds = int(seconds % 60)
    milliseconds = int(round((seconds - int(seconds)) * 1000))
    if milliseconds == 1000:
        whole_seconds += 1
        milliseconds = 0
    return f"{hours:02d}:{minutes:02d}:{whole_seconds:02d},{milliseconds:03d}"


def escape_ass(text: str) -> str:
    return (
        text.replace("\\", "\\\\")
        .replace("{", "\\{")
        .replace("}", "\\}")
        .replace("\n", "\\N")
    )


def normalize_caption_text(text: str) -> str:
    text = re.sub(r"\s+", " ", text).strip()
    words = text.split()
    if len(words) > 16:
        text = " ".join(words[:16])
    return text


def wrap_caption_lines(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont, max_width: int) -> list[str]:
    words = text.split()
    lines: list[str] = []
    current = ""
    for word in words:
        candidate = f"{current} {word}".strip()
        if current and draw.textlength(candidate, font=font) > max_width:
            lines.append(current)
            current = word
        else:
            current = candidate
    if current:
        lines.append(current)
    return lines or [text]


def load_caption_font(size: int) -> ImageFont.FreeTypeFont:
    candidates = [
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
        "/System/Library/Fonts/Supplemental/Arial.ttf",
        "/Library/Fonts/Arial Unicode.ttf",
    ]
    for font_path in candidates:
        path = Path(font_path)
        if path.exists():
            return ImageFont.truetype(str(path), size=size)
    return ImageFont.load_default(size=size)


def format_concat_path(path: Path) -> str:
    return "'" + str(path.resolve()).replace("'", "'\\''") + "'"


ASS_TEMPLATE = """[Script Info]
ScriptType: v4.00+
WrapStyle: 0
ScaledBorderAndShadow: yes
YCbCr Matrix: TV.709
PlayResX: {width}
PlayResY: {height}

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Arial,76,&H00FFFFFF,&H0000D7FF,&H00141414,&H90000000,-1,0,0,0,100,100,0,0,1,4,1,2,90,90,330,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
{events}
"""
