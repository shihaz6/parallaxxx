"""Optional API key for the research endpoints.

When `API_KEY` is set, requests must send it in the X-API-Key header. When it is empty,
no check is made.
"""

from hmac import compare_digest

from fastapi import Header, HTTPException, status

from app.config import get_settings


def require_api_key(x_api_key: str | None = Header(default=None)) -> None:
    expected = get_settings().api_key
    if not expected:
        return
    if x_api_key is None or not compare_digest(x_api_key.encode("utf-8"), expected.encode("utf-8")):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing or invalid API key")
