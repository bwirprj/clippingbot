import httpx

import app.services.minimax as minimax
from app.services.minimax import (
    CandidateRiskFlags,
    MAX_CLIP_CANDIDATES,
    ViralityMetrics,
    analyze_viral_moments,
    calculate_virality_score,
    normalize_candidates,
    parse_json_array,
    parse_metrics,
    should_reject_candidate,
)
from app.services.subtitle_parser import SubtitleChunk


def test_normalize_candidates_clamps_duration() -> None:
    chunks = [
        SubtitleChunk(start=0, end=60, text="Opening hook"),
        SubtitleChunk(start=60, end=180, text="Main story"),
    ]

    candidates = normalize_candidates(
        [{"start": 10, "end": 160, "score": 120, "title": "A", "reason": "B"}],
        chunks,
    )

    assert candidates[0].end - candidates[0].start == 120
    assert candidates[0].score == 100


def test_calculate_virality_score_uses_backend_weights_and_penalties() -> None:
    metrics = ViralityMetrics(
        hook_strength=90,
        emotional_intensity=80,
        retention_tension=70,
        story_momentum=60,
        controversy_score=50,
        relatability=40,
        information_density=80,
        quoteability=70,
    )

    assert calculate_virality_score(metrics, CandidateRiskFlags()) == 74
    assert calculate_virality_score(metrics, CandidateRiskFlags(weak_opening=True, needs_context=True)) == 54


def test_normalize_candidates_accepts_v2_payload_and_recomputes_score() -> None:
    chunks = [
        SubtitleChunk(start=0, end=30, text="I thought the deal was done."),
        SubtitleChunk(start=30, end=80, text="Then everything collapsed and I had to start over."),
    ]

    candidates = normalize_candidates(
        {
            "schema_version": "viral_moment_metrics.v2",
            "candidates": [
                {
                    "source_window_id": "win_000001",
                    "start": 0,
                    "end": 70,
                    "score": 10,
                    "title": "Everything collapsed",
                    "reason": "Strong reversal",
                    "metrics": {
                        "hook_strength": 90,
                        "emotional_intensity": 85,
                        "retention_tension": 80,
                        "story_momentum": 75,
                        "controversy_score": 20,
                        "relatability": 70,
                        "information_density": 80,
                        "quoteability": 75,
                    },
                    "evidence": {"hook": "I thought the deal was done", "retention": "Then everything collapsed"},
                    "risk_flags": {"sensitive_claim": True},
                }
            ],
        },
        chunks,
    )

    assert candidates[0].score == 74
    assert candidates[0].scoring_version == "viral_moment_metrics.v2"
    assert candidates[0].source_window_id == "win_000001"
    assert candidates[0].metrics.hook_strength == 90
    assert candidates[0].evidence.hook == "I thought the deal was done"
    assert candidates[0].risk_flags.sensitive_claim is True


def test_parse_json_array_accepts_object_with_candidates() -> None:
    parsed = parse_json_array(
        '{"schema_version":"viral_moment_metrics.v2","candidates":[{"start":0,"end":30}]}'
    )

    assert parsed == [{"start": 0, "end": 30}]


def test_normalize_candidates_returns_top_ten() -> None:
    chunks = [
        SubtitleChunk(start=index * 30, end=(index + 1) * 30, text=f"Moment {index} has a surprising turn")
        for index in range(12)
    ]
    raw_candidates = [
        {
            "start": index * 30,
            "end": index * 30 + 25,
            "score": 60 + index,
            "title": f"Moment {index}",
            "reason": "Ranked candidate",
        }
        for index in range(12)
    ]

    candidates = normalize_candidates(raw_candidates, chunks)

    assert len(candidates) == MAX_CLIP_CANDIDATES
    assert candidates[0].title == "Moment 11"
    assert candidates[-1].title == "Moment 2"


def test_parse_metrics_scales_zero_to_ten_llm_scores() -> None:
    metrics = parse_metrics(
        {
            "hook_strength": 9,
            "emotional_intensity": 8,
            "retention_tension": 8,
            "story_momentum": 7,
            "controversy_score": 2,
            "relatability": 7,
            "information_density": 8,
            "quoteability": 6,
        }
    )

    assert metrics.hook_strength == 90
    assert metrics.controversy_score == 20


def test_should_reject_candidate_rejects_invalid_duration() -> None:
    assert should_reject_candidate(
        start=0,
        end=10,
        transcript_preview="This is too short to be a strong standalone clip.",
        metrics=ViralityMetrics(
            hook_strength=80,
            emotional_intensity=70,
            retention_tension=70,
            information_density=70,
        ),
        risk_flags=CandidateRiskFlags(),
    )


def test_analyze_viral_moments_retries_with_compact_windows_after_timeout(monkeypatch) -> None:
    chunks = [
        SubtitleChunk(
            start=index * 130,
            end=index * 130 + 8,
            text=("Kenapa bisnis ini gagal padahal semua orang bilang growth? " * 12) + str(index),
        )
        for index in range(50)
    ]
    prompts: list[str] = []

    class FakeResponse:
        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict:
            return {
                "choices": [
                    {
                        "message": {
                            "content": (
                                '{"schema_version":"viral_moment_metrics.v2","candidates":[{'
                                '"source_window_id":"win_000001","start":0,"end":30,'
                                '"title":"Kenapa bisnis gagal","reason":"Strong opening question",'
                                '"metrics":{"hook_strength":90,"emotional_intensity":75,'
                                '"retention_tension":80,"story_momentum":70,"controversy_score":65,'
                                '"relatability":70,"information_density":75,"quoteability":70},'
                                '"evidence":{"hook":"Kenapa bisnis ini gagal"},'
                                '"risk_flags":{}}]}'
                            )
                        }
                    }
                ]
            }

    def fake_post(*args, **kwargs) -> FakeResponse:
        prompts.append(kwargs["json"]["messages"][1]["content"])
        if len(prompts) == 1:
            raise httpx.ReadTimeout("timed out")
        return FakeResponse()

    monkeypatch.setattr(minimax.settings, "minimax_api_key", "test-token")
    monkeypatch.setattr(minimax.settings, "minimax_retry_windows", 12)
    monkeypatch.setattr(minimax.settings, "minimax_retry_text_chars", 120)
    monkeypatch.setattr(minimax, "log_event", lambda *args, **kwargs: None)
    monkeypatch.setattr(minimax.httpx, "post", fake_post)

    candidates = analyze_viral_moments(chunks, job_id="job")

    assert len(prompts) == 2
    assert "Return 10 to 14 candidates" in prompts[0]
    assert "Return 8 to 10 candidates" in prompts[1]
    assert len(prompts[1]) < len(prompts[0])
    assert any(candidate.scoring_version == "viral_moment_metrics.v2" for candidate in candidates)
