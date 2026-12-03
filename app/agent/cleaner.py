"""Turns raw HTML pages into readable plain text for the research agent."""

import re

from bs4 import BeautifulSoup, Tag

# Elements that never contain article prose.
NOISE_TAGS = (
    "script",
    "style",
    "noscript",
    "template",
    "svg",
    "iframe",
    "form",
    "button",
    "nav",
    "header",
    "footer",
    "aside",
)

# Preferred containers for the main content, most specific first.
CONTENT_SELECTORS = ("article", "main", "[role=main]")

_SPACES = re.compile(r"[ \t\r\f\v]+")


def html_to_text(html: str, max_chars: int) -> str:
    """Extract the main readable text from an HTML document.

    Scripts, styles, navigation and page chrome are removed. If the page has
    an <article> or <main> element, only that part is kept. The result is
    capped at `max_chars`, cut at a word boundary.
    """
    if not html or max_chars <= 0:
        return ""

    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(NOISE_TAGS):
        tag.decompose()

    root = _find_content_root(soup) or soup.body or soup
    text = root.get_text(separator="\n")
    return truncate(_normalise(text), max_chars)


def truncate(text: str, max_chars: int) -> str:
    """Cap text at `max_chars`, preferring to cut at the last whitespace."""
    if len(text) <= max_chars:
        return text
    cut = text[:max_chars]
    boundary = cut.rfind(" ")
    if boundary > max_chars * 0.8:
        cut = cut[:boundary]
    return cut.rstrip() + "…"


def _find_content_root(soup: BeautifulSoup) -> Tag | None:
    for selector in CONTENT_SELECTORS:
        candidates = soup.select(selector)
        if candidates:
            # Take the candidate with the most text, in case a page has several.
            return max(candidates, key=lambda tag: len(tag.get_text()))
    return None


def _normalise(text: str) -> str:
    """One line per block of text, with runs of spaces collapsed and blank lines dropped."""
    lines = (_SPACES.sub(" ", line).strip() for line in text.splitlines())
    return "\n".join(line for line in lines if line)
