"""Tests for YouTube sources: recognising video links, and turning captions into labelled source text."""

import asyncio

import httpx
import pytest

from app.agent.cleaner import html_to_text
from app.agent.fetcher import PageFetcher
from app.agent.runner import ResearchRunner
from app.agent.youtube import video_id_from_url
from app.schemas import JobStatus, Source
from tests.conftest import FakeLLM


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


VIDEO_URL = "https://www.youtube.com/watch?v=jNQXAC9IVRw"


def run_with_channel(store, fake_search, channel_response):
    """Run one research round over a YouTube video and a web page. Returns the job's sources and oEmbed calls."""
    oembed_calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/oembed":
            oembed_calls.append(request.url.params["url"])
            if channel_response is None:
                return httpx.Response(404)
            return httpx.Response(200, json=channel_response)
        return httpx.Response(404)

    fetcher = PageFetcher(
        client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        transcript_fetcher=lambda video_id: None,  # no captions: the publisher is still recorded
    )
    fake_search.results = {
        "query one": [
            Source(title="A video", url=VIDEO_URL, snippet="video"),
            Source(title="An article", url="https://a.example", snippet="article"),
        ]
    }
    runner = ResearchRunner(
        store=store,
        search=fake_search,
        llm=FakeLLM(queries=["query one"]),
        max_search_queries=1,
        max_results_per_query=5,
        max_research_rounds=1,
        page_fetcher=fetcher,
    )
    job = store.create("What does the channel say?")
    finished = asyncio.run(runner.run(job.id))
    assert finished.status == JobStatus.COMPLETED
    return {source.url: source for source in finished.sources}, oembed_calls


def test_runner_sets_the_channel_as_publisher_for_youtube_sources(store, fake_search):
    by_url, oembed_calls = run_with_channel(
        store, fake_search, channel_response={"author_name": "National Broadcaster"}
    )

    assert by_url[VIDEO_URL].publisher == "National Broadcaster"
    # Web sources have no publisher from the backend; the UI derives it from the host.
    assert by_url["https://a.example"].publisher is None
    # One oEmbed request per YouTube source.
    assert oembed_calls == [VIDEO_URL]


def test_youtube_source_has_no_publisher_when_the_channel_is_unknown(store, fake_search):
    by_url, _ = run_with_channel(store, fake_search, channel_response=None)

    assert by_url[VIDEO_URL].publisher is None
