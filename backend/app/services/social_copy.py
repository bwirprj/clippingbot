import json
import re
from dataclasses import asdict, dataclass
from typing import Any


MAX_TIKTOK_HASHTAGS = 8
MAX_YOUTUBE_HASHTAGS = 3


@dataclass(frozen=True)
class SocialCopy:
    tiktok_caption: str
    youtube_shorts_title: str
    youtube_shorts_description: str
    tiktok_hashtags: list[str]
    youtube_hashtags: list[str]
    seo_keywords: list[str]

    @property
    def json(self) -> str:
        return compact_json(asdict(self))


def build_social_copy(
    *,
    title: str,
    reason: str,
    transcript_preview: str,
    evidence: dict[str, str] | None = None,
) -> SocialCopy:
    evidence = evidence or {}
    quote = first_present(
        evidence.get("quote"),
        evidence.get("hook"),
        quoteable_line(transcript_preview),
        title,
    )
    source_text = " ".join([title, reason, transcript_preview, " ".join(evidence.values())])
    keywords = extract_keywords(source_text)
    primary_keyword = keywords[0] if keywords else clean_caption_fragment(title)
    secondary_keyword = keywords[1] if len(keywords) > 1 else ""
    hook = clean_caption_fragment(quote)

    tiktok_caption = truncate_sentence(
        f"{hook} Ini momen {primary_keyword} yang bikin kepikiran. Setuju atau enggak?",
        180,
    )
    youtube_title = truncate_sentence(title_from_parts(title, primary_keyword), 96)
    description_seed = f"{hook} Potongan ini membahas {primary_keyword}"
    if secondary_keyword:
        description_seed += f" dan {secondary_keyword}"
    youtube_description = truncate_sentence(description_seed + ".", 190)

    topic_hashtags = hashtag_candidates(keywords, source_text)
    tiktok_hashtags = limit_unique(
        [*topic_hashtags, "#PodcastIndonesia", "#CeritaViral", "#TikTokIndonesia"],
        MAX_TIKTOK_HASHTAGS,
    )
    youtube_hashtags = limit_unique(
        [topic_hashtags[0] if topic_hashtags else "#Shorts", "#Shorts", "#YouTubeShorts"],
        MAX_YOUTUBE_HASHTAGS,
    )

    return SocialCopy(
        tiktok_caption=tiktok_caption,
        youtube_shorts_title=youtube_title,
        youtube_shorts_description=youtube_description,
        tiktok_hashtags=tiktok_hashtags,
        youtube_hashtags=youtube_hashtags,
        seo_keywords=keywords[:8],
    )


def normalize_social_copy(value: Any, *, fallback: SocialCopy) -> SocialCopy:
    source = value if isinstance(value, dict) else {}
    tiktok_caption = clean_caption_fragment(source.get("tiktok_caption")) or fallback.tiktok_caption
    youtube_title = clean_caption_fragment(source.get("youtube_shorts_title")) or fallback.youtube_shorts_title
    youtube_description = clean_caption_fragment(source.get("youtube_shorts_description")) or fallback.youtube_shorts_description
    tiktok_hashtags = parse_hashtags(source.get("tiktok_hashtags"), MAX_TIKTOK_HASHTAGS) or fallback.tiktok_hashtags
    youtube_hashtags = parse_hashtags(source.get("youtube_hashtags"), MAX_YOUTUBE_HASHTAGS) or fallback.youtube_hashtags
    seo_keywords = parse_keywords(source.get("seo_keywords")) or fallback.seo_keywords
    return SocialCopy(
        tiktok_caption=truncate_sentence(tiktok_caption, 220),
        youtube_shorts_title=truncate_sentence(youtube_title, 100),
        youtube_shorts_description=truncate_sentence(youtube_description, 260),
        tiktok_hashtags=tiktok_hashtags,
        youtube_hashtags=youtube_hashtags[:MAX_YOUTUBE_HASHTAGS],
        seo_keywords=seo_keywords[:10],
    )


def social_copy_from_json(value: str | None, *, title: str, reason: str, transcript_preview: str, evidence: dict[str, str]) -> dict:
    fallback = build_social_copy(
        title=title,
        reason=reason,
        transcript_preview=transcript_preview,
        evidence=evidence,
    )
    if not value:
        return asdict(fallback)
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError:
        return asdict(fallback)
    return asdict(normalize_social_copy(parsed, fallback=fallback))


def extract_keywords(text: str) -> list[str]:
    cleaned = re.sub(r"[^\w\s-]", " ", text.lower())
    words = [word for word in cleaned.split() if useful_keyword(word)]
    phrases: list[str] = contextual_keywords(cleaned)

    for phrase in domain_phrases():
        if phrase in cleaned:
            phrases.append(phrase)

    for index in range(0, max(0, len(words) - 1)):
        phrase_words = words[index : index + 2]
        phrase = " ".join(phrase_words)
        if 9 <= len(phrase) <= 28:
            phrases.append(phrase)

    ranked_words = sorted(set(words), key=lambda word: (-words.count(word), words.index(word)))
    phrases.extend(ranked_words[:8])
    return limit_unique([keyword_title(phrase) for phrase in phrases if 2 < len(phrase) <= 34], 10)


def hashtag_candidates(keywords: list[str], transcript: str) -> list[str]:
    contextual = contextual_hashtags(transcript.lower())
    hashtags: list[str] = list(contextual)
    keyword_hashtags = [to_hashtag(keyword) for keyword in keywords]
    if len(contextual) < 4:
        hashtags.extend(tag for tag in keyword_hashtags if tag not in hashtags)
    hashtags = [tag for tag in hashtags if 1 < len(tag) <= 34]
    return [tag for tag in limit_unique(hashtags, 6) if tag != "#"]


def contextual_keywords(text: str) -> list[str]:
    keywords: list[str] = []
    if any(word in text for word in ("dividen", "saham", "investor", "investasi", "portfolio", "cuan")):
        keywords.extend(["dividen", "investasi saham", "investor indonesia", "edukasi keuangan"])
    if any(word in text for word in ("kopi", "barista", "espresso", "latte")):
        keywords.extend(["kopi indonesia", "barista", "espresso", "kompetisi kopi"])
    if any(word in text for word in (" ai ", "artificial intelligence", "gemini", "chatgpt", "agen")):
        keywords.extend(["ai indonesia", "belajar ai", "tools ai", "produktif pakai ai"])
    if any(word in text for word in ("bisnis", "jualan", "pebisnis", "customer", "profit")):
        keywords.extend(["belajar bisnis", "bisnis indonesia", "strategi bisnis"])
    if any(word in text for word in ("pacar", "mantan", "cinta", "hubungan", "komitmen", "hts")):
        keywords.extend(["relationship", "cerita cinta", "hubungan tanpa status", "komitmen"])
    if any(word in text for word in ("jepang", "tokyo", "nagano", "saporo", "kobe")):
        keywords.extend(["travel jepang", "liburan jepang", "nagano", "wisata jepang"])
    if any(word in text for word in ("guru", "murid", "anak-anak", "sekolah")):
        keywords.extend(["cerita guru", "dunia pendidikan", "guru indonesia"])
    if any(word in text for word in ("konten", "creator", "fyp", "podcast")):
        keywords.extend(["content creator", "podcast indonesia", "bikin konten"])
    return keywords


def contextual_hashtags(text: str) -> list[str]:
    hashtags: list[str] = []
    if any(word in text for word in ("dividen", "saham", "investor", "investasi", "portfolio", "cuan")):
        hashtags.extend(["#Dividen", "#InvestasiSaham", "#InvestorIndonesia", "#EdukasiKeuangan"])
    if any(word in text for word in ("kopi", "barista", "espresso")):
        hashtags.extend(["#KopiIndonesia", "#BaristaIndonesia", "#Espresso"])
    if any(word in text for word in (" ai ", "artificial intelligence", "gemini", "chatgpt")):
        hashtags.extend(["#AIIndonesia", "#BelajarAI"])
    if any(word in text for word in ("bisnis", "uang", "pebisnis", "jualan")):
        hashtags.extend(["#BisnisIndonesia", "#BelajarBisnis"])
    if any(word in text for word in ("pacar", "mantan", "cinta", "hubungan", "komitmen", "hts")):
        hashtags.extend(["#RelationshipTalk", "#CeritaCinta", "#HubunganTanpaStatus"])
    if any(word in text for word in ("jepang", "tokyo", "nagano", "saporo", "kobe")):
        hashtags.extend(["#Jepang", "#TravelJepang"])
    if any(word in text for word in ("guru", "murid", "anak-anak", "sekolah")):
        hashtags.extend(["#CeritaGuru", "#GuruIndonesia"])
    if any(word in text for word in ("konten", "creator", "podcast")):
        hashtags.extend(["#ContentCreator", "#PodcastIndonesia"])
    return hashtags


def parse_hashtags(value: Any, limit: int) -> list[str]:
    if isinstance(value, str):
        raw_items = re.findall(r"#?[\w-]+", value)
    elif isinstance(value, list):
        raw_items = [str(item) for item in value]
    else:
        raw_items = []
    return limit_unique([to_hashtag(item) for item in raw_items], limit)


def parse_keywords(value: Any) -> list[str]:
    if isinstance(value, str):
        raw_items = re.split(r"[,#\n]", value)
    elif isinstance(value, list):
        raw_items = [str(item) for item in value]
    else:
        raw_items = []
    return limit_unique([keyword_title(item) for item in raw_items if item.strip()], 10)


def useful_keyword(word: str) -> bool:
    if len(word) < 4:
        return False
    if word in keyword_stopwords():
        return False
    return not word.isdigit()


def keyword_stopwords() -> set[str]:
    return {
        "yang",
        "untuk",
        "dari",
        "dengan",
        "karena",
        "kalau",
        "banget",
        "jadi",
        "atau",
        "dalam",
        "sama",
        "saya",
        "kamu",
        "mereka",
        "this",
        "that",
        "with",
        "from",
        "about",
        "clip",
        "candidate",
    }


def domain_phrases() -> tuple[str, ...]:
    return (
        "content creator",
        "instant gratification",
        "youtube shorts",
        "tiktok indonesia",
        "kopi indonesia",
        "juara dunia",
        "pacaran doang",
        "tanpa komitmen",
        "salah pilih",
        "bikin konten",
        "belajar bisnis",
        "belajar ai",
    )


def to_hashtag(value: str) -> str:
    cleaned = re.sub(r"^#+", "", value.strip())
    words = re.findall(r"[A-Za-z0-9À-ž]+", cleaned)
    if not words:
        return "#"
    return "#" + "".join(word[:1].upper() + word[1:] for word in words)[:48]


def keyword_title(value: str) -> str:
    return re.sub(r"\s+", " ", value.strip()).title()


def title_from_parts(title: str, keyword: str) -> str:
    cleaned = clean_caption_fragment(title)
    if keyword and keyword.lower() not in cleaned.lower():
        return f"{cleaned}: {keyword}"
    return cleaned


def quoteable_line(text: str) -> str:
    sentences = [sentence.strip() for sentence in re.split(r"(?<=[.!?])\s+", text) if sentence.strip()]
    if not sentences:
        return ""
    return max(sentences[:5], key=lambda sentence: (has_tension(sentence), -abs(len(sentence) - 90)))[:180]


def has_tension(text: str) -> bool:
    return any(marker in text.lower() for marker in ("tapi", "ternyata", "kenapa", "padahal", "enggak", "gagal"))


def first_present(*values: str | None) -> str:
    return next((clean_caption_fragment(value) for value in values if clean_caption_fragment(value)), "")


def clean_caption_fragment(value: Any) -> str:
    text = str(value or "")
    text = re.sub(r"\s+", " ", text).strip()
    return text.strip(" \"'")


def truncate_sentence(value: str, limit: int) -> str:
    text = clean_caption_fragment(value)
    if len(text) <= limit:
        return text
    truncated = text[:limit].rsplit(" ", 1)[0].strip()
    return truncated.rstrip(".,;:") + "..."


def limit_unique(items: list[str], limit: int) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        cleaned = clean_caption_fragment(item)
        key = cleaned.lower()
        if not cleaned or key in seen:
            continue
        seen.add(key)
        result.append(cleaned)
        if len(result) >= limit:
            break
    return result


def compact_json(value: dict[str, Any]) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
