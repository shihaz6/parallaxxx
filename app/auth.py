"""Optional API keys for the research endpoints.

When `API_KEYS` (name:key pairs) or `API_KEY` (the legacy single key, named "default")
is set, requests must send a key in the X-API-Key header. The key identifies the
caller. When neither is set, no check is made and the caller is None.
"""

from hmac import compare_digest

from fastapi import Header, HTTPException, status

from app.config import get_settings, parse_api_keys


def require_api_key(x_api_key: str | None = Header(default=None)) -> str | None:
    """Return the caller's user name, or None when no keys are configured.

    Every configured key is compared, so the time taken does not show which name matched.
    """
    settings = get_settings()
    keys = parse_api_keys(settings.api_keys, settings.api_key)
    if not keys:
        return None
    if x_api_key is not None:
        presented = x_api_key.encode("utf-8")
        matched: str | None = None
        for name, key in keys.items():
            if compare_digest(presented, key.encode("utf-8")) and matched is None:
                matched = name
        if matched is not None:
            return matched
    raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing or invalid API key")
