from pathlib import Path

from app.services.subtitle_parser import clean_text, parse_timestamp, parse_vtt, transcript_between


def test_parse_timestamp_accepts_vtt_formats() -> None:
    assert parse_timestamp("00:01.500") == 1.5
    assert parse_timestamp("01:02:03.250") == 3723.25
    assert parse_timestamp("00:01:02,125") == 62.125


def test_parse_vtt_chunks(tmp_path: Path) -> None:
    subtitle = tmp_path / "sample.vtt"
    subtitle.write_text(
        """WEBVTT

00:00:01.000 --> 00:00:04.000
<c>First line</c>

00:00:05.000 --> 00:00:08.500
Second line
""",
        encoding="utf-8",
    )

    chunks = parse_vtt(subtitle)
    assert len(chunks) == 2
    assert chunks[0].text == "First line"
    assert chunks[1].end == 8.5
    assert transcript_between(chunks, 0, 6) == "First line Second line"


def test_clean_text_decodes_entities_and_removes_speaker_cues() -> None:
    text = clean_text(["&gt;&gt; And if I were in this &amp; that"])

    assert text == "And if I were in this & that"


def test_parse_vtt_cleans_youtube_speaker_cues(tmp_path: Path) -> None:
    subtitle = tmp_path / "sample.vtt"
    subtitle.write_text(
        """WEBVTT

00:00:01.000 --> 00:00:04.000
roughly $4 trillion. &gt;&gt; Drugs,<00:00:02.159><c> human</c><00:00:02.479><c> trafficking</c>

00:00:05.000 --> 00:00:08.500
&gt;&gt; And if I were in this hypothetical scenario
""",
        encoding="utf-8",
    )

    chunks = parse_vtt(subtitle)
    assert chunks[0].text == "roughly $4 trillion. Drugs, human trafficking"
    assert chunks[1].text == "And if I were in this hypothetical scenario"


def test_parse_vtt_collapses_rolling_auto_caption_overlap(tmp_path: Path) -> None:
    subtitle = tmp_path / "sample.vtt"
    subtitle.write_text(
        """WEBVTT

00:03:03.360 --> 00:03:03.750
It's kind of a ghost, so you can't trace
it.

00:03:03.750 --> 00:03:03.760
it.

00:03:03.760 --> 00:03:06.710
it.
&gt;&gt; These<00:03:04.080><c> people</c><00:03:04.400><c> are</c><00:03:04.640><c> ghosts</c><00:03:05.200><c> flying</c><00:03:05.680><c> 30,000</c><00:03:06.400><c> ft</c>

00:03:06.710 --> 00:03:06.720
&gt;&gt; These people are ghosts flying 30,000 ft

00:03:06.720 --> 00:03:07.509
&gt;&gt; These people are ghosts flying 30,000 ft
around<00:03:07.040><c> us.</c>

00:03:07.509 --> 00:03:07.519
around us.

00:03:07.519 --> 00:03:09.589
around us.
&gt;&gt; That's<00:03:07.760><c> Andrea</c><00:03:08.159><c> Costa.</c><00:03:08.720><c> He</c><00:03:08.879><c> actually</c><00:03:09.120><c> came</c><00:03:09.360><c> to</c>
""",
        encoding="utf-8",
    )

    chunks = parse_vtt(subtitle)
    assert [chunk.text for chunk in chunks] == [
        "It's kind of a ghost, so you can't trace it.",
        "These people are ghosts flying 30,000 ft",
        "around us.",
        "That's Andrea Costa. He actually came to",
    ]
