"""Retry for transient HTTP failures: rate limits, server errors and dropped connections.

Used by the model backends and the search providers. Client errors such as 400 or 401
are not retried, because repeating them cannot succeed.
"""

import asyncio
from collections.abc import Awaitable, Callable

import httpx

RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})
DEFAULT_ATTEMPTS = 3
# Seconds before the first retry. The wait doubles on each further attempt.
DEFAULT_BASE_DELAY = 1.0
MAX_DELAY = 30.0


async def send_with_retry(
    send: Callable[[], Awaitable[httpx.Response]],
    attempts: int = DEFAULT_ATTEMPTS,
) -> httpx.Response:
    """Call `send` until it gets a response that is not retryable, or attempts run out.

    Returns the final response, which may still be an error status: the caller
    decides how to report it. Re-raises the last transport error if every attempt failed.
    """
    for attempt in range(1, attempts + 1):
        is_last = attempt == attempts
        try:
            response = await send()
        except httpx.TransportError:
            if is_last:
                raise
            await asyncio.sleep(_backoff(attempt, None))
            continue

        if response.status_code in RETRYABLE_STATUS_CODES and not is_last:
            await asyncio.sleep(_backoff(attempt, response))
            continue
        return response

    raise AssertionError("unreachable: the loop always returns or raises")


def _backoff(attempt: int, response: httpx.Response | None) -> float:
    """Seconds to wait before the next attempt, honouring a numeric Retry-After header."""
    if response is not None:
        retry_after = response.headers.get("retry-after", "").strip()
        if retry_after.isdigit():
            return min(float(retry_after), MAX_DELAY)
    return min(DEFAULT_BASE_DELAY * 2 ** (attempt - 1), MAX_DELAY)
