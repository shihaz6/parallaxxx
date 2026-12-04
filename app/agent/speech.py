"""Audio briefings: the finished report read aloud.

Groq's speech endpoint accepts at most 200 characters per request and returns WAV only,
so the briefing is split at sentence boundaries, each piece is synthesized separately,
and the WAV pieces are joined into one file.
"""

import io
import re
import struct
import wave

import httpx

from app.agent.retry import send_with_retry

GROQ_SPEECH_URL = "https://api.groq.com/openai/v1/audio/speech"
GROQ_MAX_INPUT_CHARS = 200

_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")
_CITATION = re.compile(r"\[\d+(?:\s*,\s*\d+)*\]")
_MARKDOWN_LINK = re.compile(r"\[([^\]]+)\]\([^)]*\)")
_MARKDOWN_MARKS = re.compile(r"[#*_`>]+")


class SpeechError(RuntimeError):
    """Raised when speech synthesis fails."""


def speech_text(report: str) -> str:
    """The report as plain text for reading aloud: citation numbers, links and markup removed."""
    text = _CITATION.sub("", report)
    text = _MARKDOWN_LINK.sub(r"\1", text)
    lines = [re.sub(r"^\s*(?:[-+]|\d+\.)\s+", "", _MARKDOWN_MARKS.sub("", line)).strip() for line in text.splitlines()]
    return " ".join(" ".join(line for line in lines if line).split())


def limit_text(text: str, max_chars: int) -> str:
    """Keep whole sentences up to `max_chars`. A single longer sentence is cut at a word boundary."""
    kept = ""
    for sentence in _SENTENCE_END.split(text.strip()):
        candidate = f"{kept} {sentence}".strip()
        if len(candidate) > max_chars:
            if not kept:
                return _cut_at_word(sentence, max_chars)
            break
        kept = candidate
    return kept


def split_for_speech(text: str, max_chars: int = GROQ_MAX_INPUT_CHARS) -> list[str]:
    """Pieces of at most `max_chars` characters, broken at sentence ends where possible."""
    pieces: list[str] = []
    current = ""
    for sentence in _SENTENCE_END.split(text.strip()):
        for part in _fit(sentence, max_chars):
            if current and len(current) + 1 + len(part) > max_chars:
                pieces.append(current)
                current = part
            else:
                current = f"{current} {part}".strip()
    if current:
        pieces.append(current)
    return pieces


def _fit(sentence: str, max_chars: int) -> list[str]:
    if len(sentence) <= max_chars:
        return [sentence]
    parts: list[str] = []
    current = ""
    for word in sentence.split():
        if current and len(current) + 1 + len(word) > max_chars:
            parts.append(current)
            current = word
        else:
            current = f"{current} {word}".strip()
    if current:
        parts.append(current)
    return parts


def _cut_at_word(text: str, max_chars: int) -> str:
    cut = text[:max_chars]
    return cut[: cut.rfind(" ")] if " " in cut else cut


def _pcm_from_wav(segment: bytes) -> tuple[tuple[int, int, int], bytes]:
    """(channels, sample rate, bytes per sample) and the raw samples of a WAV file.

    The size fields in the header are not trusted. Groq's streamed WAV files set them to
    0xFFFFFFFF, which the wave module cannot read, so the samples are taken from the data
    chunk to the end of the file.
    """
    fmt_at = segment.find(b"fmt ")
    data_at = segment.find(b"data")
    if segment[:4] != b"RIFF" or fmt_at < 0 or data_at < 0 or data_at < fmt_at:
        raise SpeechError("Speech service did not return a WAV file")
    channels = struct.unpack_from("<H", segment, fmt_at + 10)[0]
    rate = struct.unpack_from("<I", segment, fmt_at + 12)[0]
    bits = struct.unpack_from("<H", segment, fmt_at + 22)[0]
    width = bits // 8
    samples = segment[data_at + 8 :]
    frame_bytes = channels * width
    return (channels, rate, width), samples[: len(samples) - len(samples) % frame_bytes]


def join_wav(segments: list[bytes]) -> bytes:
    """Concatenate WAV files that share one format (channels, sample rate, sample width)."""
    if not segments:
        raise SpeechError("No audio to join")
    params, samples = _pcm_from_wav(segments[0])
    parts = [samples]
    for segment in segments[1:]:
        other, more = _pcm_from_wav(segment)
        if other != params:
            raise SpeechError("Audio segments have different formats")
        parts.append(more)

    out = io.BytesIO()
    channels, rate, width = params
    with wave.open(out, "wb") as target:
        target.setnchannels(channels)
        target.setsampwidth(width)
        target.setframerate(rate)
        target.writeframes(b"".join(parts))
    return out.getvalue()


class GroqSpeech:
    """Text to speech with Groq's Orpheus models. Each call synthesizes up to 200 characters."""

    def __init__(
        self,
        api_key: str,
        model: str,
        voice: str,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        if not api_key:
            raise SpeechError("GROQ_API_KEY is not set")
        self._api_key = api_key
        self._model = model
        self._voice = voice
        self._client = client or httpx.AsyncClient(timeout=60.0)

    async def synthesize(self, text: str) -> bytes:
        body = {"model": self._model, "input": text, "voice": self._voice, "response_format": "wav"}
        headers = {"Authorization": f"Bearer {self._api_key}"}
        try:
            response = await send_with_retry(
                lambda: self._client.post(GROQ_SPEECH_URL, headers=headers, json=body)
            )
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise SpeechError(f"Groq speech request failed: {exc}") from exc
        return response.content

    async def briefing(self, report: str, max_chars: int) -> bytes:
        """The report read aloud, shortened to `max_chars` characters, as one WAV file."""
        text = limit_text(speech_text(report), max_chars)
        if not text:
            raise SpeechError("The report has no text to read aloud")
        segments = [await self.synthesize(piece) for piece in split_for_speech(text)]
        return join_wav(segments)
