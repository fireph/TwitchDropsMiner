"""Tests for the WebUI API-key authentication (webui/api_key.py)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from webui import api_key
from webui.auth import AuthManager


@pytest.fixture
def key_file(tmp_path, monkeypatch):
    monkeypatch.setattr(api_key, "CONFIG_PATH", tmp_path)
    monkeypatch.setattr(api_key, "API_KEY_PATH", tmp_path / "webui_api_key")
    return tmp_path / "webui_api_key"


class _Req:
    """Minimal stand-in for a Starlette Request."""

    def __init__(self, path, method="GET", headers=None, cookies=None):
        self.url = SimpleNamespace(path=path)
        self.method = method
        self.headers = headers or {}
        self.cookies = cookies or {}


# ---------------------------------------------------------------------------
# Key storage
# ---------------------------------------------------------------------------


def test_load_generates_and_persists(key_file):
    key = api_key.load_api_key()
    assert key
    assert key_file.exists()
    assert api_key.load_api_key() == key


def test_regenerate_changes_key(key_file):
    first = api_key.load_api_key()
    second = api_key.regenerate_api_key()
    assert second != first
    assert api_key.load_api_key() == second


def test_check_api_key(key_file):
    key = api_key.load_api_key()
    assert api_key.check_api_key(key)
    assert not api_key.check_api_key("wrong")
    assert not api_key.check_api_key("")
    assert not api_key.check_api_key(None)


# ---------------------------------------------------------------------------
# Header extraction and route matching
# ---------------------------------------------------------------------------


def test_extract_api_key(key_file):
    assert api_key.extract_api_key(_Req("/x", headers={"x-api-key": "abc"})) == "abc"
    assert (
        api_key.extract_api_key(_Req("/x", headers={"authorization": "Bearer abc"}))
        == "abc"
    )
    assert (
        api_key.extract_api_key(_Req("/x", headers={"authorization": "bearer abc"}))
        == "abc"
    )
    assert api_key.extract_api_key(_Req("/x")) is None
    assert (
        api_key.extract_api_key(_Req("/x", headers={"authorization": "Basic abc"}))
        is None
    )


def test_is_protected(monkeypatch):
    monkeypatch.setattr(api_key, "PROTECTED_API_ROUTES", ("/reload", "/status"))
    assert api_key.is_protected("/reload")
    assert api_key.is_protected("/status")
    assert not api_key.is_protected("/health")
    assert not api_key.is_protected("/reloaded")


# ---------------------------------------------------------------------------
# Middleware decision (AuthManager._request_allowed / _unauthorized)
# ---------------------------------------------------------------------------


def test_request_allowed_when_auth_disabled(key_file, monkeypatch):
    monkeypatch.setattr(api_key, "PROTECTED_API_ROUTES", ("/status",))
    monkeypatch.setattr(AuthManager, "AUTH_ENABLED", False)
    am = AuthManager.__new__(AuthManager)
    key = api_key.load_api_key()

    assert am._request_allowed(_Req("/"))
    assert am._request_allowed(_Req("/health"))
    assert not am._request_allowed(_Req("/status"))
    assert am._request_allowed(_Req("/status", headers={"x-api-key": key}))
    assert not am._request_allowed(_Req("/status", headers={"x-api-key": "wrong"}))


def test_request_allowed_when_auth_enabled(key_file, monkeypatch):
    monkeypatch.setattr(api_key, "PROTECTED_API_ROUTES", ("/status",))
    monkeypatch.setattr(AuthManager, "AUTH_ENABLED", True)
    am = AuthManager.__new__(AuthManager)
    am._secret = "secret"
    am._valid_jwt = lambda token: token == "good"
    key = api_key.load_api_key()

    assert am._request_allowed(_Req("/", cookies={"tdm_auth": "good"}))
    assert not am._request_allowed(_Req("/", cookies={"tdm_auth": "bad"}))
    assert am._request_allowed(_Req("/status", headers={"x-api-key": key}))
    assert not am._request_allowed(_Req("/status"))


def test_unauthorized_response_types(key_file, monkeypatch):
    monkeypatch.setattr(api_key, "PROTECTED_API_ROUTES", ("/status",))
    monkeypatch.setattr(AuthManager, "AUTH_ENABLED", True)
    am = AuthManager.__new__(AuthManager)

    assert am._unauthorized(_Req("/status")).status_code == 401
    assert am._unauthorized(_Req("/", method="POST")).status_code == 401
    assert am._unauthorized(_Req("/")).status_code == 303
