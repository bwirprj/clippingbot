import json
import re
from dataclasses import asdict, dataclass, field
from typing import Any

import httpx

from app.config import get_settings
from app.services.activity_log import log_event
from app.services.social_copy import SocialCopy, build_social_copy, normalize_social_copy
from app.services.subtitle_parser import SubtitleChunk, transcript_between


settings = get_settings()

SCORING_VERSION_V2 = "viral_moment_metrics.v2"
SCORING_VERSION_LEGACY = "legacy.single_score"
MAX_CLIP_CANDIDATES = 10
MAX_RAW_LLM_CANDIDATES = 16
MINIMAX_PRIMARY_WINDOWS = 40
MINIMAX_PRIMARY_TEXT_LIMIT = 900
MINIMAX_PRIMARY_CANDIDATE_RANGE = "10 to 14"
MINIMAX_COMPACT_CANDIDATE_RANGE = "8 to 10"
METRIC_KEYS = (
    "hook_strength",
    "emotional_intensity",
    "retention_tension",
    "story_momentum",
    "controversy_score",
    "relatability",
    "information_density",
    "quoteability",
)
RISK_FLAG_KEYS = (
    "needs_context",
    "weak_opening",
    "excessive_filler",
    "repetitive",
    "sensitive_claim",
)
WEIGHTS = {
    "hook_strength": 0.30,
    "emotional_intensity": 0.20,
    "retention_tension": 0.15,
    "story_momentum": 0.10,
    "controversy_score": 0.10,
    "relatability": 0.05,
    "information_density": 0.05,
    "quoteability": 0.05,
}


@dataclass(frozen=True)
class ViralityMetrics:
    hook_strength: int = 0
    emotional_intensity: int = 0
    retention_tension: int = 0
    story_momentum: int = 0
    controversy_score: int = 0
    relatability: int = 0
    information_density: int = 0
    quoteability: int = 0


@dataclass(frozen=True)
class MetricEvidence:
    hook: str = ""
    emotion: str = ""
    retention: str = ""
    story: str = ""
    controversy: str = ""
    relatability: str = ""
    density: str = ""
    quote: str = ""


@dataclass(frozen=True)
class CandidateRiskFlags:
    needs_context: bool = False
    weak_opening: bool = False
    excessive_filler: bool = False
    repetitive: bool = False
    sensitive_claim: bool = False


@dataclass(frozen=True)
class ClipCandidate:
    start: float
    end: float
    score: int
    title: str
    reason: str
    transcript_preview: str
    metrics: ViralityMetrics = field(default_factory=ViralityMetrics)
    evidence: MetricEvidence = field(default_factory=MetricEvidence)
    risk_flags: CandidateRiskFlags = field(default_factory=CandidateRiskFlags)
    social_copy: SocialCopy | None = None
    scoring_version: str = SCORING_VERSION_LEGACY
    source_window_id: str | None = None

    @property
    def metrics_json(self) -> str:
        return compact_json(asdict(self.metrics))

    @property
    def evidence_json(self) -> str:
        return compact_json(asdict(self.evidence))

    @property
    def risk_flags_json(self) -> str:
        return compact_json(asdict(self.risk_flags))

    @property
    def social_copy_json(self) -> str:
        social_copy = self.social_copy or build_social_copy(
            title=self.title,
            reason=self.reason,
            transcript_preview=self.transcript_preview,
            evidence=asdict(self.evidence),
        )
        return social_copy.json


@dataclass(frozen=True)
class MiniMaxAttempt:
    name: str
    max_windows: int
    text_limit: int
    candidate_range: str


SYSTEM_PROMPT = """You are a short-form retention analyst and viral clip editor.

Your job is to evaluate transcript windows from long-form YouTube content and identify moments with the highest retention potential for TikTok, YouTube Shorts, and Instagram Reels.

Optimize for scroll-stopping openings, emotional pressure, curiosity gaps, unresolved tension, story escalation, conflict, surprising statements, comment potential, quoteable lines, and concise value per second.

Do not optimize for educational completeness, politeness, balanced perspective, full context, or summarization quality.

Return strict JSON only. Do not use markdown. Do not invent transcript lines. Every evidence string must be grounded in the provided transcript.

Return this schema:
{
  "schema_version": "viral_moment_metrics.v2",
  "candidates": [
    {
      "source_window_id": "win_000001",
      "start": 12.0,
      "end": 75.0,
      "title": "Short title",
      "reason": "Why it can work",
      "metrics": {
        "hook_strength": 0,
        "emotional_intensity": 0,
        "retention_tension": 0,
        "story_momentum": 0,
        "controversy_score": 0,
        "relatability": 0,
        "information_density": 0,
        "quoteability": 0
      },
      "evidence": {
        "hook": "",
        "emotion": "",
        "retention": "",
        "story": "",
        "controversy": "",
        "relatability": "",
        "density": "",
        "quote": ""
      },
      "risk_flags": {
        "needs_context": false,
        "weak_opening": false,
        "excessive_filler": false,
        "repetitive": false,
        "sensitive_claim": false
      },
      "social_copy": {
        "tiktok_caption": "Indonesian TikTok caption, 100-180 chars",
        "youtube_shorts_title": "SEO title, max 100 chars",
        "youtube_shorts_description": "YouTube Shorts description, max 220 chars",
        "tiktok_hashtags": ["#NicheTopic", "#AudienceTopic"],
        "youtube_hashtags": ["#PrimaryTopic", "#Shorts", "#YouTubeShorts"],
        "seo_keywords": ["keyword phrase", "keyword phrase"]
      }
    }
  ]
}
"""


def analyze_viral_moments(chunks: list[SubtitleChunk], job_id: str | None = None) -> list[ClipCandidate]:
    if not chunks:
        return []
    if not settings.minimax_api_key:
        log_event("MiniMax token empty, using local heuristic scoring", stage="analysis", job_id=job_id)
        return heuristic_candidates(chunks)

    attempts = [
        MiniMaxAttempt(
            name="primary",
            max_windows=MINIMAX_PRIMARY_WINDOWS,
            text_limit=MINIMAX_PRIMARY_TEXT_LIMIT,
            candidate_range=MINIMAX_PRIMARY_CANDIDATE_RANGE,
        ),
        MiniMaxAttempt(
            name="compact_retry",
            max_windows=settings.minimax_retry_windows,
            text_limit=settings.minimax_retry_text_chars,
            candidate_range=MINIMAX_COMPACT_CANDIDATE_RANGE,
        ),
    ]
    last_error: Exception | None = None

    for attempt_index, attempt in enumerate(attempts, start=1):
        payload_windows = build_analysis_windows(chunks, max_windows=attempt.max_windows, text_limit=attempt.text_limit)
        user_prompt = build_user_prompt(payload_windows, candidate_range=attempt.candidate_range)
        log_event(
            "Sending transcript windows to MiniMax",
            stage="analysis",
            job_id=job_id,
            extra={
                "chunks": len(chunks),
                "windows": len(payload_windows),
                "attempt": attempt.name,
                "prompt_chars": len(user_prompt),
                "timeout_seconds": settings.minimax_timeout_seconds,
                "scoring_version": SCORING_VERSION_V2,
            },
        )
        try:
            content = request_minimax_completion(user_prompt)
            candidates = normalize_candidates(parse_json_payload(content), chunks)
            log_event(
                "MiniMax returned clip candidates",
                stage="analysis",
                job_id=job_id,
                extra={"clips": len(candidates), "attempt": attempt.name},
            )
            return candidates
        except httpx.TimeoutException as exc:
            last_error = exc
            if attempt_index < len(attempts):
                log_event(
                    "MiniMax timed out; retrying with compact transcript windows",
                    level="warning",
                    stage="analysis",
                    job_id=job_id,
                    extra={"attempt": attempt.name, "next_attempt": attempts[attempt_index].name},
                )
                continue
            break
        except (httpx.HTTPError, KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
            last_error = exc
            break

    log_event(
        f"MiniMax analysis failed, using local heuristic scoring: {last_error}",
        level="warning",
        stage="analysis",
        job_id=job_id,
    )
    return heuristic_candidates(chunks)


def request_minimax_completion(user_prompt: str) -> str:
    timeout = httpx.Timeout(
        timeout=settings.minimax_timeout_seconds,
        connect=15.0,
        read=settings.minimax_timeout_seconds,
        write=30.0,
        pool=15.0,
    )
    response = httpx.post(
        f"{settings.minimax_base_url.rstrip('/')}/chat/completions",
        headers={
            "Authorization": f"Bearer {settings.minimax_api_key}",
            "Content-Type": "application/json",
        },
        json={
            "model": settings.minimax_model,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": 0.2,
        },
        timeout=timeout,
    )
    response.raise_for_status()
    data = response.json()
    return data["choices"][0]["message"]["content"]


def build_user_prompt(payload_windows: list[dict[str, Any]], candidate_range: str = MINIMAX_PRIMARY_CANDIDATE_RANGE) -> str:
    return (
        'Analyze these transcript windows and return schema_version "viral_moment_metrics.v2".\n\n'
        "Rules:\n"
        f"- Return {candidate_range} candidates before backend deduplication.\n"
        "- Each candidate must be between 20 and 120 seconds.\n"
        "- Spread candidates across distinct moments instead of clustering around one topic.\n"
        "- Prefer strong openings in the first 3 seconds of the candidate.\n"
        "- Penalize generic introductions, slow setup, filler, repetition, and weak payoff.\n"
        "- The final virality_score is calculated by backend, so only provide metric scores.\n"
        "- Scores must be calibrated. Do not give every metric a high score.\n"
        "- Use exact evidence from transcript where possible.\n"
        "- If a candidate needs too much missing context, set needs_context=true.\n\n"
        "Social copy rules for Indonesian TikTok and YouTube Shorts:\n"
        "- Keep all captions grounded in the transcript. Do not invent claims, names, or facts.\n"
        "- tiktok_caption: 100-180 chars, natural Indonesian, key searchable words early, one curiosity or comment prompt.\n"
        "- youtube_shorts_title: max 100 chars, clear search phrase, no clickbait beyond the transcript.\n"
        "- youtube_shorts_description: max 220 chars, one compact context sentence plus platform-relevant keywords.\n"
        "- tiktok_hashtags: 5-8 hashtags, mix niche/context/audience/broad; avoid irrelevant spam.\n"
        "- youtube_hashtags: max 3 hashtags; prioritize the most specific searchable topic first.\n"
        "- seo_keywords: 4-8 Indonesian keyword phrases that match the clip context.\n\n"
        "Metric definitions:\n"
        "- hook_strength: probability the opening stops scrolling\n"
        "- emotional_intensity: emotional pressure in the segment\n"
        "- retention_tension: curiosity, suspense, delayed payoff\n"
        "- story_momentum: setup, escalation, consequence, payoff movement\n"
        "- controversy_score: disagreement/comment potential\n"
        "- relatability: audience self-identification\n"
        "- information_density: value per second, low filler\n"
        "- quoteability: memorable/caption-worthy phrasing\n\n"
        "Candidate transcript windows:\n"
        + json.dumps(payload_windows, ensure_ascii=False)
    )


def parse_json_payload(content: str) -> dict[str, Any]:
    content = strip_json_fence(content)
    try:
        parsed = json.loads(content)
    except json.JSONDecodeError:
        match = re.search(r"(\{[\s\S]*\}|\[[\s\S]*\])", content)
        if not match:
            raise
        parsed = json.loads(match.group(0))

    if isinstance(parsed, list):
        return {"schema_version": SCORING_VERSION_LEGACY, "candidates": parsed}
    if isinstance(parsed, dict):
        candidates = parsed.get("candidates")
        if isinstance(candidates, list):
            return parsed
        raise ValueError("MiniMax response object must include a candidates array")
    raise ValueError("MiniMax response must be a JSON object or array")


def parse_json_array(content: str) -> list[dict]:
    payload = parse_json_payload(content)
    candidates = payload.get("candidates", [])
    if not isinstance(candidates, list):
        raise ValueError("MiniMax response must include a candidates array")
    return candidates


def strip_json_fence(content: str) -> str:
    content = content.strip()
    if content.startswith("```"):
        content = re.sub(r"^```(?:json)?", "", content, flags=re.IGNORECASE).strip()
        content = re.sub(r"```$", "", content).strip()
    return content


def normalize_candidates(raw_payload: dict[str, Any] | list[dict], chunks: list[SubtitleChunk]) -> list[ClipCandidate]:
    payload = {"schema_version": SCORING_VERSION_LEGACY, "candidates": raw_payload} if isinstance(raw_payload, list) else raw_payload
    raw_candidates = payload.get("candidates", [])
    if not isinstance(raw_candidates, list):
        raise ValueError("Candidate payload must include a candidates array")

    normalized: list[ClipCandidate] = []
    video_start = min(chunk.start for chunk in chunks)
    video_end = max(chunk.end for chunk in chunks)

    for index, item in enumerate(raw_candidates[:MAX_RAW_LLM_CANDIDATES], start=1):
        if not isinstance(item, dict):
            continue
        candidate = normalize_candidate(item, chunks, video_start, video_end, index)
        if not candidate:
            continue
        if is_duplicate_candidate(candidate, normalized):
            continue
        normalized.append(candidate)

    normalized.sort(key=lambda item: (item.score, item.metrics.hook_strength), reverse=True)

    if len(normalized) < MAX_CLIP_CANDIDATES:
        for fallback in heuristic_candidates(chunks):
            if is_duplicate_candidate(fallback, normalized):
                continue
            normalized.append(fallback)
            if len(normalized) == MAX_CLIP_CANDIDATES:
                break

    normalized.sort(key=lambda item: (item.score, item.metrics.hook_strength), reverse=True)
    return normalized[:MAX_CLIP_CANDIDATES]


def normalize_candidate(
    item: dict[str, Any],
    chunks: list[SubtitleChunk],
    video_start: float,
    video_end: float,
    index: int,
) -> ClipCandidate | None:
    start = parse_float(item.get("start"), video_start)
    end = parse_float(item.get("end"), start + 60)
    start = max(video_start, start)
    end = min(video_end, end)
    if end <= start:
        return None
    if end - start > 120:
        end = start + 120

    has_v2_metrics = isinstance(item.get("metrics"), dict)
    title = str(item.get("title") or f"Clip candidate {index}")[:120]
    reason = str(item.get("reason") or "Potentially engaging transcript moment")[:500]
    transcript_preview = transcript_between(chunks, start, end)
    source_window_id = item.get("source_window_id")
    source_window_id = str(source_window_id)[:80] if source_window_id else None

    if has_v2_metrics:
        metrics = parse_metrics(item.get("metrics"))
        risk_flags = parse_risk_flags(item.get("risk_flags"))
        if should_reject_candidate(start, end, transcript_preview, metrics, risk_flags):
            return None
        score = calculate_virality_score(metrics, risk_flags)
        evidence = parse_evidence(item.get("evidence"))
        scoring_version = str(item.get("scoring_version") or SCORING_VERSION_V2)
    else:
        score = clamp_score(item.get("score", item.get("virality_score", 70)))
        metrics = approximate_metrics_from_score(score, transcript_preview)
        risk_flags = CandidateRiskFlags()
        evidence = MetricEvidence(hook=first_sentence(transcript_preview), quote=quoteable_line(transcript_preview))
        scoring_version = str(item.get("scoring_version") or SCORING_VERSION_LEGACY)
    fallback_social_copy = build_social_copy(
        title=title,
        reason=reason,
        transcript_preview=transcript_preview,
        evidence=asdict(evidence),
    )
    social_copy = normalize_social_copy(item.get("social_copy"), fallback=fallback_social_copy)

    return ClipCandidate(
        start=start,
        end=end,
        score=score,
        title=title,
        reason=reason,
        transcript_preview=transcript_preview,
        metrics=metrics,
        evidence=evidence,
        risk_flags=risk_flags,
        social_copy=social_copy,
        scoring_version=scoring_version,
        source_window_id=source_window_id,
    )


def build_analysis_windows(
    chunks: list[SubtitleChunk],
    max_windows: int = MINIMAX_PRIMARY_WINDOWS,
    text_limit: int = MINIMAX_PRIMARY_TEXT_LIMIT,
) -> list[dict[str, Any]]:
    anchors = score_anchor_chunks(chunks)
    windows: list[dict[str, Any]] = []
    used_ranges: list[tuple[float, float]] = []
    video_end = max(chunk.end for chunk in chunks)

    for _, anchor in anchors:
        start = max(0, anchor.start - 20)
        end = min(video_end, max(anchor.end + 70, start + 45))
        if end - start > 120:
            end = start + 120
        if any(overlap_seconds(start, end, used_start, used_end) > 35 for used_start, used_end in used_ranges):
            continue
        text = transcript_between(chunks, start, end, limit=text_limit)
        windows.append(
            {
                "window_id": f"win_{len(windows) + 1:06d}",
                "start": round(start, 2),
                "end": round(end, 2),
                "duration": round(end - start, 2),
                "word_count": len(re.findall(r"\w+", text)),
                "text": text,
            }
        )
        used_ranges.append((start, end))
        if len(windows) >= max_windows:
            break

    return windows


def heuristic_candidates(chunks: list[SubtitleChunk]) -> list[ClipCandidate]:
    scored = score_anchor_chunks(chunks)
    candidates: list[ClipCandidate] = []
    used_ranges: list[tuple[float, float]] = []
    video_end = max(chunk.end for chunk in chunks)

    for anchor_score, anchor in scored:
        start = max(0, anchor.start - 15)
        end = min(video_end, max(anchor.end + 45, start + 35))
        if end - start > 120:
            end = start + 120
        if any(overlap_seconds(start, end, used_start, used_end) > 20 for used_start, used_end in used_ranges):
            continue
        transcript_preview = transcript_between(chunks, start, end)
        metrics = approximate_metrics_from_score(anchor_score, transcript_preview)
        risk_flags = CandidateRiskFlags(weak_opening=metrics.hook_strength < 45)
        score = calculate_virality_score(metrics, risk_flags)
        candidates.append(
            ClipCandidate(
                start=start,
                end=end,
                score=score,
                title=title_from_text(anchor.text),
                reason="Fallback heuristic: strong keywords, questions, or emotional punctuation.",
                transcript_preview=transcript_preview,
                metrics=metrics,
                evidence=MetricEvidence(hook=first_sentence(transcript_preview), quote=quoteable_line(transcript_preview)),
                risk_flags=risk_flags,
                social_copy=build_social_copy(
                    title=title_from_text(anchor.text),
                    reason="Fallback heuristic: strong keywords, questions, or emotional punctuation.",
                    transcript_preview=transcript_preview,
                    evidence={"hook": first_sentence(transcript_preview), "quote": quoteable_line(transcript_preview)},
                ),
                scoring_version="local.heuristic.v2",
            )
        )
        used_ranges.append((start, end))
        if len(candidates) == MAX_CLIP_CANDIDATES:
            return sorted(candidates, key=lambda item: (item.score, item.metrics.hook_strength), reverse=True)

    return sorted(candidates, key=lambda item: (item.score, item.metrics.hook_strength), reverse=True)


def calculate_virality_score(metrics: ViralityMetrics, risk_flags: CandidateRiskFlags | None = None) -> int:
    values = asdict(metrics)
    base_score = sum(values[key] * weight for key, weight in WEIGHTS.items())
    penalty = 0
    if risk_flags:
        if risk_flags.needs_context:
            penalty += 8
        if risk_flags.weak_opening:
            penalty += 12
        if risk_flags.excessive_filler:
            penalty += 10
        if risk_flags.repetitive:
            penalty += 8
        if risk_flags.sensitive_claim:
            penalty += 3
    return clamp_score(round(base_score - penalty))


def should_reject_candidate(
    start: float,
    end: float,
    transcript_preview: str,
    metrics: ViralityMetrics,
    risk_flags: CandidateRiskFlags,
) -> bool:
    duration = end - start
    if duration < 20 or duration > 120:
        return True
    if not transcript_preview.strip():
        return True
    return False


def parse_metrics(value: Any) -> ViralityMetrics:
    source = value if isinstance(value, dict) else {}
    raw_scores = [parse_float(source.get(key), 0) for key in METRIC_KEYS]
    multiplier = 10 if raw_scores and max(raw_scores) <= 10 else 1
    return ViralityMetrics(**{key: clamp_score(parse_float(source.get(key), 0) * multiplier) for key in METRIC_KEYS})


def parse_evidence(value: Any) -> MetricEvidence:
    source = value if isinstance(value, dict) else {}
    allowed = MetricEvidence.__dataclass_fields__.keys()
    return MetricEvidence(**{key: str(source.get(key) or "")[:240] for key in allowed})


def parse_risk_flags(value: Any) -> CandidateRiskFlags:
    source = value if isinstance(value, dict) else {}
    return CandidateRiskFlags(**{key: bool(source.get(key, False)) for key in RISK_FLAG_KEYS})


def approximate_metrics_from_score(score: int, text: str) -> ViralityMetrics:
    score = clamp_score(score)
    words = re.findall(r"\w+", text.lower())
    question_bonus = 7 if "?" in text else 0
    emotion_bonus = min(12, sum(1 for word in words if word in emotion_keywords()) * 3)
    controversy_bonus = min(18, sum(1 for word in words if word in controversy_keywords()) * 4)
    density = clamp_score(55 + min(len(words), 80) // 3)
    return ViralityMetrics(
        hook_strength=clamp_score(score + question_bonus),
        emotional_intensity=clamp_score(score - 8 + emotion_bonus),
        retention_tension=clamp_score(score - 5 + question_bonus),
        story_momentum=clamp_score(score - 12),
        controversy_score=clamp_score(45 + controversy_bonus),
        relatability=clamp_score(score - 16 + emotion_bonus // 2),
        information_density=density,
        quoteability=clamp_score(score - 12 + (8 if quoteable_line(text) else 0)),
    )


def score_anchor_chunks(chunks: list[SubtitleChunk]) -> list[tuple[int, SubtitleChunk]]:
    scored: list[tuple[int, SubtitleChunk]] = []
    keywords = {
        "mistake",
        "secret",
        "truth",
        "brutal",
        "crazy",
        "never",
        "always",
        "why",
        "how",
        "money",
        "growth",
        "failed",
        "lesson",
        "problem",
        "solusi",
        "rahasia",
        "gagal",
        "uang",
        "kenapa",
        "pelajaran",
        "ternyata",
        "takut",
        "panik",
        "hancur",
        "mati",
        "bangkrut",
    }
    for chunk in chunks:
        words = re.findall(r"\w+", chunk.text.lower())
        keyword_hits = sum(1 for word in words if word in keywords)
        punctuation_hits = chunk.text.count("!") + chunk.text.count("?")
        score = min(100, 45 + keyword_hits * 9 + punctuation_hits * 5 + min(len(words), 40))
        scored.append((score, chunk))

    scored.sort(key=lambda item: item[0], reverse=True)
    return scored


def is_duplicate_candidate(candidate: ClipCandidate, existing: list[ClipCandidate]) -> bool:
    for item in existing:
        if overlap_ratio(candidate.start, candidate.end, item.start, item.end) > 0.60:
            return True
    return False


def overlap_ratio(start_a: float, end_a: float, start_b: float, end_b: float) -> float:
    overlap = overlap_seconds(start_a, end_a, start_b, end_b)
    shorter = min(end_a - start_a, end_b - start_b)
    if shorter <= 0:
        return 0.0
    return overlap / shorter


def title_from_text(text: str) -> str:
    cleaned = re.sub(r"\s+", " ", text).strip()
    words = cleaned.split()
    title = " ".join(words[:8]).strip(" .,!?:;")
    return title or "Clip candidate"


def first_sentence(text: str) -> str:
    sentences = re.split(r"(?<=[.!?])\s+", text.strip())
    return sentences[0][:200] if sentences and sentences[0] else ""


def quoteable_line(text: str) -> str:
    sentences = [sentence.strip() for sentence in re.split(r"(?<=[.!?])\s+", text) if sentence.strip()]
    if not sentences:
        return ""
    return max(sentences[:4], key=lambda sentence: (has_contrast_marker(sentence), -abs(len(sentence) - 90)))[:200]


def has_contrast_marker(text: str) -> bool:
    return any(marker in text.lower() for marker in ("but", "tapi", "padahal", "ternyata", "instead", "malah"))


def emotion_keywords() -> set[str]:
    return {
        "takut",
        "panik",
        "marah",
        "sedih",
        "nangis",
        "hancur",
        "gagal",
        "kehilangan",
        "mati",
        "bangkrut",
        "fear",
        "angry",
        "regret",
        "lost",
        "broke",
        "failed",
    }


def controversy_keywords() -> set[str]:
    return {
        "salah",
        "bohong",
        "korupsi",
        "penjara",
        "denda",
        "politik",
        "wrong",
        "lie",
        "prison",
        "corrupt",
        "scam",
        "illegal",
    }


def parse_float(value: Any, fallback: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return fallback


def clamp_score(value: Any) -> int:
    try:
        score = int(round(float(value)))
    except (TypeError, ValueError):
        return 0
    return max(0, min(score, 100))


def compact_json(value: dict[str, Any]) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def overlap_seconds(start_a: float, end_a: float, start_b: float, end_b: float) -> float:
    return max(0.0, min(end_a, end_b) - max(start_a, start_b))
