import html
import re
from dataclasses import dataclass
from pathlib import Path


TIMESTAMP_RE = re.compile(
    r"(?P<start>\d{1,2}:\d{2}:\d{2}[.,]\d{3}|\d{1,2}:\d{2}[.,]\d{3})\s*-->\s*"
    r"(?P<end>\d{1,2}:\d{2}:\d{2}[.,]\d{3}|\d{1,2}:\d{2}[.,]\d{3})"
)
TAG_RE = re.compile(r"<[^>]+>")
SPEAKER_CUE_RE = re.compile(r"(^|\s)>>+\s*")
ROLLING_CAPTION_GAP_SECONDS = 0.35


@dataclass(frozen=True)
class SubtitleChunk:
    start: float
    end: float
    text: str


def parse_timestamp(value: str) -> float:
    value = value.replace(",", ".")
    parts = value.split(":")
    if len(parts) == 3:
        hours, minutes, seconds = parts
    elif len(parts) == 2:
        hours = "0"
        minutes, seconds = parts
    else:
        raise ValueError(f"Invalid subtitle timestamp: {value}")
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


def clean_text(lines: list[str]) -> str:
    joined = " ".join(line.strip() for line in lines if line.strip())
    joined = TAG_RE.sub("", joined)
    joined = html.unescape(html.unescape(joined))
    joined = SPEAKER_CUE_RE.sub(" ", joined)
    joined = re.sub(r"\s+", " ", joined)
    return joined.strip()


def parse_vtt(path: Path) -> list[SubtitleChunk]:
    blocks: list[SubtitleChunk] = []
    current_time: tuple[float, float] | None = None
    text_lines: list[str] = []

    for raw_line in path.read_text(encoding="utf-8-sig", errors="ignore").splitlines():
        line = raw_line.strip()
        match = TIMESTAMP_RE.search(line)
        if match:
            if current_time and text_lines:
                text = clean_text(text_lines)
                if text:
                    blocks.append(SubtitleChunk(current_time[0], current_time[1], text))
            current_time = (parse_timestamp(match.group("start")), parse_timestamp(match.group("end")))
            text_lines = []
            continue

        if not line or line.upper() == "WEBVTT" or line.startswith("NOTE"):
            if current_time and text_lines:
                text = clean_text(text_lines)
                if text:
                    blocks.append(SubtitleChunk(current_time[0], current_time[1], text))
                current_time = None
                text_lines = []
            continue

        if current_time:
            text_lines.append(line)

    if current_time and text_lines:
        text = clean_text(text_lines)
        if text:
            blocks.append(SubtitleChunk(current_time[0], current_time[1], text))

    return dedupe_chunks(blocks)


def dedupe_chunks(chunks: list[SubtitleChunk]) -> list[SubtitleChunk]:
    deduped: list[SubtitleChunk] = []
    last_key: tuple[float, float, str] | None = None
    for chunk in chunks:
        text = chunk.text
        if deduped and chunk.start - deduped[-1].end <= ROLLING_CAPTION_GAP_SECONDS:
            text = trim_leading_overlap(deduped[-1].text, text)
        text = text.strip()
        if not text:
            continue

        key = (round(chunk.start, 2), round(chunk.end, 2), text)
        if key == last_key:
            continue
        deduped.append(SubtitleChunk(start=chunk.start, end=chunk.end, text=text))
        last_key = key
    return deduped


def trim_leading_overlap(previous_text: str, current_text: str) -> str:
    previous_words = previous_text.split()
    current_words = current_text.split()
    if not previous_words or not current_words:
        return current_text

    previous_normalized = [normalize_overlap_word(word) for word in previous_words]
    current_normalized = [normalize_overlap_word(word) for word in current_words]
    max_overlap = min(len(previous_normalized), len(current_normalized))
    for overlap in range(max_overlap, 0, -1):
        previous_tail = previous_normalized[-overlap:]
        current_head = current_normalized[:overlap]
        if previous_tail == current_head and all(current_head):
            return " ".join(current_words[overlap:])
    return current_text


def normalize_overlap_word(word: str) -> str:
    return re.sub(r"[^0-9a-z]+", "", word.lower())


def chunks_to_prompt_payload(chunks: list[SubtitleChunk]) -> list[dict[str, float | str]]:
    return [{"start": chunk.start, "end": chunk.end, "text": chunk.text} for chunk in chunks]


def transcript_between(chunks: list[SubtitleChunk], start: float, end: float, limit: int = 420) -> str:
    text = " ".join(chunk.text for chunk in chunks if chunk.end >= start and chunk.start <= end)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "..."
