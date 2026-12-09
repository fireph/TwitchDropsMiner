"""Which Twitch login flow the WebUI uses.

Kept free of GUI imports so both ``webui.patches`` (which installs the login
hooks before ``Twitch`` is constructed) and the login adapter can read it.
"""

from __future__ import annotations

import os

from constants import ClientType, ClientInfo

DEFAULT_LOGIN_MODE = "android-browser"


def login_mode() -> str:
    """Return the configured flow, defaulting to the embedded browser."""
    mode = os.environ.get("WEBUI_TWITCH_LOGIN", DEFAULT_LOGIN_MODE).strip().lower()
    return mode or DEFAULT_LOGIN_MODE


def browser_login_enabled() -> bool:
    return login_mode() == DEFAULT_LOGIN_MODE


def device_code_login() -> bool:
    return not browser_login_enabled()


def login_client_type() -> ClientInfo:
    """
    Client id Twitch issues the access token for.

    The device-code endpoint rejects the ``ANDROID_APP`` and ``WEB`` client ids;
    only the Smart Box client accepts it, and Twitch binds the token to it. The
    miner's default client type stays ``ANDROID_APP`` outside this login mode.
    """
    if device_code_login():
        return ClientType.SMARTBOX
    return ClientType.ANDROID_APP
