"""YouTube videos as sources: their captions, labelled with the channel that published them.

Captions come from YouTube's public caption data through `youtube-transcript-api`.
Videos without captions, with captions turned off, or that are unavailable give no source
text, and the runner falls back to the search snippet.
"""

import logging
import re
from urllib.parse import parse_qs, urlparse

from youtube_transcript_api import YouTubeTranscriptApi

logger = logging.getLogger(__name__)

PREFERRED_LANGUAGES = ("en", "en-US", "en-GB")
OEMBED_URL = "https://www.youtube.com/oembed"
VIDEO_ID_PATTERN = re.compile(r"[A-Za-z0-9_-]{11}")


def video_id_from_url(url: str) -> str | None:
    """Return the video ID for YouTube watch, short, embed and youtu.be links. None for anything else."""
    parsed = urlparse(url)
    host = parsed.netloc.lower()
    host = host.removeprefix("www.").removeprefix("m.")

    candidate: str | None = None
    if host == "youtu.be":
        candidate = parsed.path.lstrip("/").split("/")[0]
    elif host in ("youtube.com", "youtube-nocookie.com"):
        if parsed.path == "/watch":
            candidate = parse_qs(parsed.query).get("v", [""])[0]
        elif parsed.path.startswith(("/shorts/", "/embed/", "/live/")):
            parts = parsed.path.split("/")
            candidate = parts[2] if len(parts) > 2 else None

    if candidate and VIDEO_ID_PATTERN.fullmatch(candidate):
        return candidate
    return None


def transcript_text(video_id: str) -> str | None:
    """The captions of a video as one block of text.

    English is preferred. If there is none, the first available language is used.
    Returns None when the video has no captions or they cannot be read.
    """
    api = YouTubeTranscriptApi()
    try:
        fetched = api.fetch(video_id, languages=PREFERRED_LANGUAGES)
    except Exception:  # no English captions, captions disabled, or video unavailable
        try:
            available = list(api.list(video_id))
            if not available:
                return None
            fetched = available[0].fetch()
        except Exception as exc:
            logger.info("No transcript for YouTube video %s: %s", video_id, exc)
            return None

    text = " ".join(snippet.text.replace("\n", " ") for snippet in fetched.snippets)
    return " ".join(text.split()) or None
