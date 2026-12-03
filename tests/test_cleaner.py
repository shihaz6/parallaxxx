"""Tests for turning HTML pages into clean text."""

from app.agent.cleaner import html_to_text, truncate


def test_removes_scripts_styles_and_navigation():
    html = """
    <html><head><style>body { color: red; }</style></head>
    <body>
      <nav>Home | About | Login</nav>
      <script>var tracking = "do not show";</script>
      <p>The real content lives here.</p>
      <footer>Copyright 2026</footer>
    </body></html>
    """

    text = html_to_text(html, max_chars=1000)

    assert "The real content lives here." in text
    assert "tracking" not in text
    assert "color: red" not in text
    assert "Home | About" not in text
    assert "Copyright" not in text


def test_prefers_article_element_over_surrounding_page():
    html = """
    <body>
      <div class="sidebar">Subscribe to our newsletter today</div>
      <article><h1>Title</h1><p>Body of the article.</p></article>
    </body>
    """

    text = html_to_text(html, max_chars=1000)

    assert text == "Title\nBody of the article."


def test_collapses_whitespace_and_blank_lines():
    html = "<body><p>  Many    spaces\there </p>\n\n\n\n<p>Second</p></body>"

    text = html_to_text(html, max_chars=1000)

    assert text == "Many spaces here\nSecond"


def test_output_is_capped_at_word_boundary():
    html = "<body><p>" + " ".join(["word"] * 500) + "</p></body>"

    text = html_to_text(html, max_chars=100)

    assert len(text) <= 101  # the cap plus the ellipsis marker
    assert text.endswith("word…")


def test_empty_or_zero_cap_returns_empty_string():
    assert html_to_text("", max_chars=100) == ""
    assert html_to_text("<p>hi</p>", max_chars=0) == ""


def test_truncate_leaves_short_text_untouched():
    assert truncate("short", max_chars=100) == "short"


def test_truncate_cuts_hard_when_no_space_is_near_the_cap():
    assert truncate("a" * 50, max_chars=10) == "a" * 10 + "…"
