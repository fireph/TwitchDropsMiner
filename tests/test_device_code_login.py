"""Tests for the device-code login flow and login mode selection."""

from __future__ import annotations

import asyncio

import pytest
from yarl import URL

import webui.translations  # noqa: F401  (merges the fork's strings)
from constants import ClientType
from webui import login_mode
from webui.adapters.login_form import LoginFormAdapter


class _Panel:
    def __init__(self) -> None:
        self.device: tuple[str, str] | None = None
        self.logins: list[tuple[str, int | None]] = []

    def update_login(self, status: str, user_id: int | None) -> None:
        self.logins.append((status, user_id))

    def set_device_code(self, user_code: str, page_url: str) -> None:
        self.device = (user_code, page_url)


class _Status:
    def update(self, status: str) -> None:
        pass


class _Manager:
    def __init__(self) -> None:
        self.main_panel = _Panel()
        self.status = _Status()
        self.messages: list[str] = []

    def print(self, message: str) -> None:
        self.messages.append(message)

    def grab_attention(self, sound: bool = True) -> None:
        pass

    async def coro_unless_closed(self, coro):
        return await coro


def test_default_login_mode_is_the_embedded_browser(monkeypatch) -> None:
    monkeypatch.delenv("WEBUI_TWITCH_LOGIN", raising=False)
    assert login_mode.login_mode() == "android-browser"
    assert login_mode.browser_login_enabled()
    assert not login_mode.device_code_login()


def test_empty_env_falls_back_to_the_embedded_browser(monkeypatch) -> None:
    monkeypatch.setenv("WEBUI_TWITCH_LOGIN", "  ")
    assert login_mode.browser_login_enabled()


def test_device_code_mode_is_opt_in(monkeypatch) -> None:
    monkeypatch.setenv("WEBUI_TWITCH_LOGIN", "device-code")
    assert login_mode.device_code_login()
    assert not login_mode.browser_login_enabled()


def test_default_client_type_stays_android_app(monkeypatch) -> None:
    monkeypatch.delenv("WEBUI_TWITCH_LOGIN", raising=False)
    assert login_mode.login_client_type() is ClientType.ANDROID_APP


def test_device_code_login_uses_the_smart_box_client(monkeypatch) -> None:
    """Twitch only issues device codes for the Smart Box client id."""
    monkeypatch.setenv("WEBUI_TWITCH_LOGIN", "device-code")
    assert login_mode.login_client_type() is ClientType.SMARTBOX


def test_ask_enter_code_shows_the_code_and_prefills_the_url(monkeypatch) -> None:
    monkeypatch.setenv("WEBUI_TWITCH_LOGIN", "device-code")
    manager = _Manager()
    adapter = LoginFormAdapter(manager)

    async def run() -> None:
        task = asyncio.create_task(
            adapter.ask_enter_code(URL("https://www.twitch.tv/activate"), "ABCDEFGH")
        )
        # Let ask_enter_code reach wait_for_login_press before confirming.
        await asyncio.sleep(0)
        adapter.confirm()
        await task

    asyncio.run(run())

    assert adapter.user_code == "ABCDEFGH"
    assert str(adapter.page_url) == (
        "https://www.twitch.tv/activate?device-code=ABCDEFGH"
    )
    assert manager.main_panel.device == (
        "ABCDEFGH",
        "https://www.twitch.tv/activate?device-code=ABCDEFGH",
    )
    assert any("ABCDEFGH" in message for message in manager.messages)


def test_ask_enter_code_keeps_existing_query_parameters(monkeypatch) -> None:
    monkeypatch.setenv("WEBUI_TWITCH_LOGIN", "device-code")
    manager = _Manager()
    adapter = LoginFormAdapter(manager)

    async def run() -> None:
        task = asyncio.create_task(
            adapter.ask_enter_code(
                URL("https://www.twitch.tv/activate?locale=de"), "ABCDEFGH"
            )
        )
        await asyncio.sleep(0)
        adapter.confirm()
        await task

    asyncio.run(run())
    assert str(adapter.page_url) == (
        "https://www.twitch.tv/activate?locale=de&device-code=ABCDEFGH"
    )
