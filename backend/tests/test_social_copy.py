from app.services.social_copy import build_social_copy, normalize_social_copy


def test_build_social_copy_is_contextual_and_platform_bounded() -> None:
    social = build_social_copy(
        title="Pacaran 4 Tahun Tanpa Komitmen",
        reason="Relatable relationship moment with strong comment potential.",
        transcript_preview="Ya Allah pacaran doang kali. Dia belum siap untuk berkomitmen, 4 tahun HTS tanpa kejelasan.",
        evidence={"quote": "Ya Allah pacaran doang kali."},
    )

    assert "pacaran" in social.tiktok_caption.lower()
    assert len(social.youtube_shorts_title) <= 100
    assert len(social.tiktok_hashtags) <= 8
    assert len(social.youtube_hashtags) <= 3
    assert any(hashtag.startswith("#") for hashtag in social.tiktok_hashtags)
    assert social.seo_keywords


def test_normalize_social_copy_falls_back_and_cleans_hashtags() -> None:
    fallback = build_social_copy(
        title="Rahasia Menang Kopi",
        reason="Coffee competition insight.",
        transcript_preview="Confidence dan kopi pilihan jadi faktor menang kompetisi barista.",
        evidence={},
    )

    social = normalize_social_copy(
        {
            "tiktok_caption": "",
            "youtube_shorts_title": "Kopi Pilihan Barista",
            "tiktok_hashtags": ["kopi indonesia", "#barista", "espresso"],
            "youtube_hashtags": ["kopi indonesia", "shorts", "barista", "extra"],
        },
        fallback=fallback,
    )

    assert social.tiktok_caption == fallback.tiktok_caption
    assert social.youtube_shorts_title == "Kopi Pilihan Barista"
    assert social.tiktok_hashtags[:3] == ["#KopiIndonesia", "#Barista", "#Espresso"]
    assert social.youtube_hashtags == ["#KopiIndonesia", "#Shorts", "#Barista"]
