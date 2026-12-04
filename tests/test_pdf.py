"""Tests for reading PDF sources: text extraction, content-type handling and failure cases."""

import asyncio

import httpx

from app.agent.cleaner import html_to_text
from app.agent.fetcher import PageFetcher, pdf_to_text


def make_pdf(text: str) -> bytes:
    """Build a one-page PDF whose only content is `text`."""
    content = f"BT /F1 18 Tf 20 100 Td ({text}) Tj ET".encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 144] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    xref_at = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_at}\n%%EOF\n".encode()
    return bytes(out)


def fetch_with(response: httpx.Response, url: str = "https://gov.example/statement") -> str | None:
    fetcher = PageFetcher(client=httpx.AsyncClient(transport=httpx.MockTransport(lambda r: response)))
    return asyncio.run(fetcher.fetch(url))


def test_pdf_text_is_extracted_and_cleaned():
    pdf = make_pdf("Hello research world")

    html = fetch_with(httpx.Response(200, content=pdf, headers={"content-type": "application/pdf"}))

    assert html is not None
    assert "Hello research world" in html_to_text(html, 1000)


def test_pdf_sent_as_generic_binary_is_read_when_the_url_ends_in_pdf():
    pdf = make_pdf("Court filing text")

    html = fetch_with(
        httpx.Response(200, content=pdf, headers={"content-type": "application/octet-stream"}),
        url="https://courts.example/filing-2026.pdf",
    )

    assert "Court filing text" in html_to_text(html, 1000)


def test_generic_binary_without_a_pdf_url_is_rejected():
    pdf = make_pdf("hidden")

    html = fetch_with(
        httpx.Response(200, content=pdf, headers={"content-type": "application/octet-stream"}),
        url="https://example.com/download",
    )

    assert html is None


def test_pdf_text_is_escaped_so_markup_in_a_document_stays_text():
    pdf = make_pdf("Tom & Jerry")

    html = fetch_with(httpx.Response(200, content=pdf, headers={"content-type": "application/pdf"}))

    assert "Tom &amp; Jerry" in html


def test_corrupt_pdf_returns_none_instead_of_raising():
    html = fetch_with(
        httpx.Response(200, content=b"%PDF-1.4 this is not a real document", headers={"content-type": "application/pdf"})
    )

    assert html is None


def test_pdf_with_no_text_layer_returns_none():
    assert pdf_to_text(b"not a pdf at all", max_pages=5) is None


def test_pdf_page_limit_is_applied():
    pdf = make_pdf("Only page")

    assert pdf_to_text(pdf, max_pages=0) is None
