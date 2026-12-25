"""API key authentication for the WebUI HTTP endpoints.

Every API endpoint requires this key, independently of ``WEBUI_AUTH``: the key
is a credential for programmatic access, while ``WEBUI_AUTH`` guards the
browser UI. ``/health`` deliberately stays unprotected so Docker's HEALTHCHECK
keeps working without credentials.

The key is generated on first use and stored in ``config/webui_api_key``. It
can be revealed, copied and regenerated from the WebUI settings.
"""

from __future__ import annotations

import hmac
import secrets

from fastapi import Request

from constants import CONFIG_PATH

API_KEY_PATH = CONFIG_PATH / "webui_api_key"

# API routes registered on the NiceGUI/FastAPI app that require the API key.
# Each feature PR appends its path here. ``/health`` is intentionally absent,
# and the browser-only routes (/login, /auth, /_nicegui, /icons, /favicon.ico)
# are handled by AuthManager._UNPROTECTED instead.
PROTECTED_API_ROUTES: tuple[str, ...] = ()

_KEY_BYTES = 32


def is_protected(path: str) -> bool:
    """Whether *path* is an API route that requires the API key."""
    return any(path == p or path.startswith(p + "/") for p in PROTECTED_API_ROUTES)


def load_api_key() -> str:
    """Return the stored API key, generating and persisting one if absent."""
    try:
        key = API_KEY_PATH.read_text(encoding="utf-8").strip()
    except OSError:
        key = ""
    return key or regenerate_api_key()


def regenerate_api_key() -> str:
    """Replace the stored API key with a fresh one and return it."""
    key = secrets.token_urlsafe(_KEY_BYTES)
    CONFIG_PATH.mkdir(parents=True, exist_ok=True)
    API_KEY_PATH.write_text(key + "\n", encoding="utf-8")
    return key


def extract_api_key(request: Request) -> str | None:
    """Read the key from ``X-API-Key`` or ``Authorization: Bearer`` headers."""
    header = request.headers.get("x-api-key")
    if header:
        return header.strip()
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() == "bearer" and token:
        return token.strip()
    return None


def check_api_key(candidate: str | None) -> bool:
    """Constant-time comparison of *candidate* against the stored key."""
    if not candidate:
        return False
    return hmac.compare_digest(candidate, load_api_key())
