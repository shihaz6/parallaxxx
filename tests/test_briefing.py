"""Tests for audio briefings: text preparation, splitting for the speech limit, WAV joining, and the endpoint."""

import asyncio
import io
import json
import wave

import httpx
import pytest

from app.agent.speech import (
    GROQ_MAX_INPUT_CHARS,
    GroqSpeech,
    SpeechError,
    join_wav,
    limit_text,
    speech_text,
    split_for_speech,
)
from app.dependencies import get_speech
from app.schemas import JobStatus


def make_wav(frames: int, rate: int = 22050) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(b"\x01\x00" * frames)
    return out.getvalue()


def read_frames(data: bytes) -> int:
    with wave.open(io.BytesIO(data), "rb") as wav:
        return wav.getnframes()


# --- Text preparation -----------------------------------------------------------


def test_speech_text_removes_citations_links_and_markup():
    report = "# Findings\n\n**Strong** evidence [1][2] shows it. See [the court](https://c.example).\n- point `code`"

    text = speech_text(report)

    assert "[" not in text and "**" not in text and "#" not in text and "`" not in text
    assert "the court" in text and "https://" not in text
    assert "Strong evidence shows it." in text


def test_limit_text_keeps_whole_sentences_up_to_the_limit():
    text = "First sentence here. Second sentence here. Third sentence is much longer than the rest."

    assert limit_text(text, 45) == "First sentence here. Second sentence here."


def test_limit_text_cuts_a_single_long_sentence_at_a_word():
    cut = limit_text("word " * 100, 30)

    assert len(cut) <= 30 and cut.endswith("word")


# --- Splitting for the 200-character limit --------------------------------------


def test_every_piece_is_within_the_speech_limit():
    text = " ".join(f"Sentence number {i} says something measured." for i in range(60))

    pieces = split_for_speech(text)

    assert pieces and all(len(piece) <= GROQ_MAX_INPUT_CHARS for piece in pieces)


def test_no_words_are_lost_when_splitting():
    text = "Short one. " + "a very long run of words " * 30 + "end."

    assert " ".join(split_for_speech(text)).split() == text.split()


def test_pieces_break_at_sentence_ends_where_possible():
    pieces = split_for_speech("One sentence. Another sentence.", max_chars=20)

    assert pieces == ["One sentence.", "Another sentence."]


# --- Joining WAV segments -------------------------------------------------------


def test_join_wav_concatenates_frames():
    joined = join_wav([make_wav(100), make_wav(250)])

    assert read_frames(joined) == 350


def streamed(wav: bytes) -> bytes:
    """A WAV whose RIFF and data size fields are 0xFFFFFFFF, as Groq returns them."""
    data_at = wav.find(b"data")
    unknown = b"\xff\xff\xff\xff"
    return wav[:4] + unknown + wav[8 : data_at + 4] + unknown + wav[data_at + 8 :]


def test_join_wav_reads_streamed_wav_with_unknown_sizes():
    joined = join_wav([streamed(make_wav(100)), streamed(make_wav(40))])

    assert read_frames(joined) == 140


def test_join_wav_rejects_non_wav_audio():
    with pytest.raises(SpeechError):
        join_wav([b"not audio at all"])


def test_join_wav_rejects_mismatched_formats():
    with pytest.raises(SpeechError):
        join_wav([make_wav(10, rate=22050), make_wav(10, rate=16000)])


def test_join_wav_rejects_no_segments():
    with pytest.raises(SpeechError):
        join_wav([])


# --- Groq request ----------------------------------------------------------------


def test_groq_speech_sends_one_request_per_piece_with_the_documented_fields():
    bodies = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        assert request.headers["authorization"] == "Bearer test-key"
        return httpx.Response(200, content=make_wav(50))

    speech = GroqSpeech(
        api_key="test-key",
        model="canopylabs/orpheus-v1-english",
        voice="troy",
        client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    audio = asyncio.run(speech.briefing("First point is clear. " + "Another point follows. " * 20, max_chars=600))

    assert len(bodies) > 1
    assert all(body["response_format"] == "wav" and body["voice"] == "troy" for body in bodies)
    assert all(len(body["input"]) <= GROQ_MAX_INPUT_CHARS for body in bodies)
    assert read_frames(audio) == 50 * len(bodies)


def test_groq_speech_error_raises_speech_error():
    speech = GroqSpeech(
        api_key="k",
        model="m",
        voice="v",
        client=httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(400))),
    )

    with pytest.raises(SpeechError):
        asyncio.run(speech.briefing("Some text to read.", max_chars=100))


def test_groq_speech_requires_a_key():
    with pytest.raises(SpeechError):
        GroqSpeech(api_key="", model="m", voice="v")


# --- Endpoint ----------------------------------------------------------------------


class FakeSpeech:
    def __init__(self):
        self.calls = 0

    async def briefing(self, report, max_chars):
        self.calls += 1
        return make_wav(10)


def completed_job(store, report="Report text for the briefing."):
    job = store.create("q")
    return store.update(job.id, status=JobStatus.COMPLETED, report=report)


def test_briefing_is_404_for_unknown_job(client):
    assert client.get("/api/research/missing/briefing.wav").status_code == 404


def test_briefing_is_409_until_the_report_is_ready(client, store):
    job = store.create("q")

    assert client.get(f"/api/research/{job.id}/briefing.wav").status_code == 409


def test_briefing_is_503_without_a_groq_key(client, store):
    job = completed_job(store)
    client.app.dependency_overrides[get_speech] = lambda: None
    try:
        assert client.get(f"/api/research/{job.id}/briefing.wav").status_code == 503
    finally:
        client.app.dependency_overrides.pop(get_speech, None)


def test_briefing_returns_wav_and_is_cached(client, store):
    job = completed_job(store)
    fake = FakeSpeech()
    client.app.dependency_overrides[get_speech] = lambda: fake
    try:
        first = client.get(f"/api/research/{job.id}/briefing.wav")
        second = client.get(f"/api/research/{job.id}/briefing.wav")
    finally:
        client.app.dependency_overrides.pop(get_speech, None)

    assert first.status_code == 200
    assert first.headers["content-type"] == "audio/wav"
    assert first.content == second.content
    assert fake.calls == 1


def test_briefing_is_502_when_speech_fails(client, store):
    job = completed_job(store)

    class Failing:
        async def briefing(self, report, max_chars):
            raise SpeechError("speech service down")

    client.app.dependency_overrides[get_speech] = lambda: Failing()
    try:
        assert client.get(f"/api/research/{job.id}/briefing.wav").status_code == 502
    finally:
        client.app.dependency_overrides.pop(get_speech, None)
