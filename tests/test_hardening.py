"""Tests for the address check on page fetching, the job store limit, and the optional API key."""

import asyncio
from types import SimpleNamespace

import httpx
import pytest

from app.agent import urlguard
from app.agent.browser import _guard_request
from app.agent.fetcher import PageFetcher
from app.agent.urlguard import UnsafeURLError, check_public_url
from app.schemas import JobStatus
from app.store import JobStore


def resolver(mapping):
    async def resolve(host):
        if host not in mapping:
            raise OSError(f"no such host {host}")
        return mapping[host]

    return resolve


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/admin",
        "http://10.1.2.3/",
        "http://192.168.0.5/router",
        "http://169.254.169.254/latest/meta-data/",
        "http://[::1]/",
        "http://[::ffff:127.0.0.1]/",
        "http://100.64.0.1/",
        "file:///etc/passwd",
        "ftp://example.com/file",
        "http:///no-host",
    ],
)
def test_private_and_non_http_urls_are_refused(url):
    with pytest.raises(UnsafeURLError):
        asyncio.run(check_public_url(url, resolver({})))


def test_public_ip_literal_is_allowed():
    asyncio.run(check_public_url("https://93.184.216.34/page", resolver({})))


def test_hostname_resolving_to_a_private_address_is_refused():
    with pytest.raises(UnsafeURLError, match="non-public"):
        asyncio.run(check_public_url("https://intranet.example/", resolver({"intranet.example": ["10.0.0.7"]})))


def test_hostname_with_one_private_address_among_public_ones_is_refused():
    mapping = {"mixed.example": ["93.184.216.34", "127.0.0.1"]}
    with pytest.raises(UnsafeURLError):
        asyncio.run(check_public_url("https://mixed.example/", resolver(mapping)))


def test_unresolvable_hostname_is_refused():
    with pytest.raises(UnsafeURLError, match="does not resolve"):
        asyncio.run(check_public_url("https://nowhere.invalid/", resolver({})))


def test_public_hostname_is_allowed():
    asyncio.run(check_public_url("https://news.example/", resolver({"news.example": ["93.184.216.34"]})))


def test_fetcher_never_contacts_a_private_address(monkeypatch):
    calls = []

    def handler(request):
        calls.append(str(request.url))
        return httpx.Response(200, text="<html><body>secret</body></html>", headers={"content-type": "text/html"})

    fetcher = PageFetcher(client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    result = asyncio.run(fetcher.fetch("http://127.0.0.1:8080/admin"))

    assert result is None
    assert calls == []


def test_redirect_hook_refuses_a_hop_to_a_private_address():
    # The default fetcher client checks every request, including redirect targets.
    async def fake_resolve(host):
        return ["93.184.216.34"] if host == "public.example" else ["10.0.0.9"]

    hook = urlguard.public_only_hook(fake_resolve)
    request = httpx.Request("GET", "http://internal.example/")

    with pytest.raises(UnsafeURLError):
        asyncio.run(hook(request))


class FakeRoute:
    def __init__(self):
        self.outcome = None

    async def abort(self):
        self.outcome = "aborted"

    async def continue_(self):
        self.outcome = "continued"


def guarded(url, resource_type="document"):
    route = FakeRoute()
    request = SimpleNamespace(url=url, resource_type=resource_type)
    asyncio.run(_guard_request(route, request))
    return route.outcome


def test_browser_guard_aborts_requests_to_private_addresses(monkeypatch):
    monkeypatch.setattr(urlguard, "resolve_host", resolver({}))
    assert guarded("http://127.0.0.1/") == "aborted"


def test_browser_guard_aborts_heavy_resources_even_for_public_urls(monkeypatch):
    assert guarded("https://93.184.216.34/pic.png", resource_type="image") == "aborted"


def test_browser_guard_allows_public_pages(monkeypatch):
    assert guarded("https://93.184.216.34/page") == "continued"


# --- Job store limit -----------------------------------------------------------


def test_store_drops_the_oldest_finished_jobs_when_full():
    store = JobStore(max_jobs=3)
    old_done = store.create("old done")
    store.update(old_done.id, status=JobStatus.COMPLETED)
    running = store.create("running")
    store.update(running.id, status=JobStatus.RUNNING)
    newer_done = store.create("newer done")
    store.update(newer_done.id, status=JobStatus.FAILED)
    store.create("fresh")

    queries = {job.query for job in store.list()}
    assert "old done" not in queries
    assert {"running", "newer done", "fresh"} <= queries


def test_store_never_drops_active_jobs():
    store = JobStore(max_jobs=2)
    first = store.create("a")
    second = store.create("b")
    store.create("c")

    assert store.get(first.id) is not None
    assert store.get(second.id) is not None


# --- Optional API key ----------------------------------------------------------


def test_api_key_is_required_when_configured(client, monkeypatch):
    import app.auth as auth

    monkeypatch.setattr(auth, "get_settings", lambda: SimpleNamespace(api_key="s3cret-key", api_keys=""))

    assert client.get("/api/research").status_code == 401
    assert client.get("/api/research", headers={"X-API-Key": "wrong"}).status_code == 401
    assert client.get("/api/research", headers={"X-API-Key": "s3cret-key"}).status_code == 200


def test_no_api_key_check_when_not_configured(client, monkeypatch):
    import app.auth as auth

    monkeypatch.setattr(auth, "get_settings", lambda: SimpleNamespace(api_key="", api_keys=""))

    assert client.get("/api/research").status_code == 200


def test_health_stays_open_when_api_key_is_configured(client, monkeypatch):
    import app.auth as auth

    monkeypatch.setattr(auth, "get_settings", lambda: SimpleNamespace(api_key="s3cret-key", api_keys=""))

    assert client.get("/health").status_code == 200
