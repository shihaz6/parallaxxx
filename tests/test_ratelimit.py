"""Tests for the request rate limit and the cap on concurrently running jobs."""

from app.dependencies import get_concurrency_limit, get_rate_limiter
from app.ratelimit import SlidingWindowLimiter
from app.schemas import JobStatus


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def test_limiter_allows_up_to_the_limit_then_reports_the_wait():
    clock = Clock()
    limiter = SlidingWindowLimiter(limit=2, window_seconds=60, clock=clock)

    assert limiter.check("ip") is None
    clock.now = 10.0
    assert limiter.check("ip") is None
    clock.now = 20.0
    assert limiter.check("ip") == 40.0  # the first hit leaves the window at t=60


def test_limiter_frees_up_once_the_window_has_passed():
    clock = Clock()
    limiter = SlidingWindowLimiter(limit=1, window_seconds=60, clock=clock)
    limiter.check("ip")

    clock.now = 60.0
    assert limiter.check("ip") is None


def test_limits_are_per_client():
    limiter = SlidingWindowLimiter(limit=1, window_seconds=60, clock=Clock())
    limiter.check("a")

    assert limiter.check("b") is None


def test_limit_of_zero_never_blocks():
    limiter = SlidingWindowLimiter(limit=0, window_seconds=60, clock=Clock())

    assert all(limiter.check("ip") is None for _ in range(100))


def test_post_over_the_rate_limit_gets_429_with_retry_after(client, store):
    from app.main import app

    limiter = SlidingWindowLimiter(2, 60)
    app.dependency_overrides[get_rate_limiter] = lambda: limiter

    assert client.post("/api/research", json={"query": "first question"}).status_code == 202
    assert client.post("/api/research", json={"query": "second question"}).status_code == 202
    blocked = client.post("/api/research", json={"query": "third question"})

    assert blocked.status_code == 429
    assert int(blocked.headers["Retry-After"]) >= 1
    assert len(store.list()) == 2


def test_post_is_refused_while_too_many_jobs_are_running(client, store):
    from app.main import app

    app.dependency_overrides[get_concurrency_limit] = lambda: 1
    running = store.create("already running")
    store.update(running.id, status=JobStatus.RUNNING)

    response = client.post("/api/research", json={"query": "one more question"})

    assert response.status_code == 429
    assert "Too many research jobs" in response.json()["detail"]
    assert len(store.list()) == 1
