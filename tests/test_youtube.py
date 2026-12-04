"""Tests for YouTube sources: recognising video links, and turning captions into labelled source text."""

import asyncio

import httpx
import pytest

from app.agent.cleaner import html_to_text
from app.agent.fetcher import PageFetcher
from app.agent.youtube import video_id_from_url


@pytest.mark.parametrize(
    "url",
    [
        "https://www.youtube.com/watch?v=jNQXAC9IVRw",
        "https://youtube.com/watch?v=jNQXAC9IVRw&t=42s",
        "https://m.youtube.com/watch?v=jNQXAC9IVRw",
        "https://youtu.be/jNQXAC9IVRw",
        "https://www.youtube.com/shorts/jNQXAC9IVRw",
        "https://www.youtube.com/embed/jNQXAC9IVRw",
        "https://www.youtube.com/live/jNQXAC9IVRw",
    ],
)
def test_recognises_youtube_video_links(url):
    assert video_id_from_url(url) == "jNQXAC9IVRw"


@pytest.mark.parametrize(
    "url",
    [
        "https://www.youtube.com/channel/UC123",
        "https://www.youtube.com/watch?v=short",
        "https://www.youtube.com/watch",
        "https://example.com/watch?v=jNQXAC9IVRw",
        "https://www.youtube.com/results?search_query=news",
    ],
)
def test_other_links_are_not_treated_as_videos(url):
    assert video_id_from_url(url) is None


def make_fetcher(transcript, channel_response=None) -> PageFetcher:
    def oembed(request: httpx.Request) -> httpx.Response:
        if channel_response is None:
            return httpx.Response(404)
        return httpx.Response(200, json=channel_response)

    return PageFetcher(
        client=httpx.AsyncClient(transport=httpx.MockTransport(oembed)),
        transcript_fetcher=lambda video_id: transcript,
    )


def test_transcript_is_labelled_with_the_channel_and_cleaned():
    fetcher = make_fetcher(
        "The minister said the budget is fixed.",
        channel_response={"author_name": "National Broadcaster"},
    )

    html = asyncio.run(fetcher.fetch("https://www.youtube.com/watch?v=jNQXAC9IVRw"))

    text = html_to_text(html, 1000)
    assert text.startswith("Channel: National Broadcaster. The minister said the budget is fixed.")


def test_transcript_is_kept_when_the_channel_name_cannot_be_read():
    fetcher = make_fetcher("Independent creator's view of the event.", channel_response=None)

    html = asyncio.run(fetcher.fetch("https://youtu.be/jNQXAC9IVRw"))

    assert "Independent creator" in html_to_text(html, 1000)
    assert "Channel:" not in html_to_text(html, 1000)


def test_video_without_captions_gives_no_source_text():
    fetcher = make_fetcher(None, channel_response={"author_name": "Some Channel"})

    assert asyncio.run(fetcher.fetch("https://www.youtube.com/watch?v=jNQXAC9IVRw")) is None


def test_transcript_text_is_escaped_as_text():
    fetcher = make_fetcher("He said \"fine\" <b>and</b> left & went.", channel_response=None)

    html = asyncio.run(fetcher.fetch("https://www.youtube.com/watch?v=jNQXAC9IVRw"))

    assert "&lt;b&gt;and&lt;/b&gt;" in html
