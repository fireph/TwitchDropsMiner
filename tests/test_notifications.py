"""Tests for the Apprise-only notification dispatcher."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any

import pytest

from webui.notifications import (
    DISCORD_DEFAULT_AVATAR_URL,
    DISCORD_DEFAULT_BOT_NAME,
    DISCORD_EMBED_COLOR,
    EVENT_KEYS,
    NotificationDispatcher,
    _apply_embed_thumbnail,
    _embed_thumbnail,
    apply_embed_color,
    normalize_discord_url,
    prepare_discord_target,
    redact_url,
    validate_urls,
)


class _FakeSettings:
    def __init__(self, **kwargs: Any) -> None:
        self.apprise_urls: list[str] = []
        self.notification_name = ""
        self.discord_bot_name = DISCORD_DEFAULT_BOT_NAME
        for key in EVENT_KEYS:
            setattr(self, f"notify_{key}", True)
        for key, value in kwargs.items():
            setattr(self, key, value)


class _FakeApprise:
    def __init__(self, *, accept: bool = True, delivered: bool = True) -> None:
        self.accept = accept
        self.delivered = delivered
        self.added: list[str] = []
        self.sent: list[tuple[str | None, str | None]] = []
        self.thumbnails: list[str] = []

    def add(self, url: str) -> bool:
        if not self.accept or "invalid" in url:
            return False
        self.added.append(url)
        return True

    def notify(self, body: str | None = None, title: str | None = None) -> bool:
        self.sent.append((title, body))
        self.thumbnails.append(_embed_thumbnail.get())
        return self.delivered


class _FakeAppriseModule:
    def __init__(self, **kwargs: Any) -> None:
        self.kwargs = kwargs
        self.instances: list[_FakeApprise] = []

    def Apprise(self) -> _FakeApprise:  # noqa: N802 - mirrors apprise's factory
        instance = _FakeApprise(**self.kwargs)
        self.instances.append(instance)
        return instance


@pytest.fixture
def dispatcher() -> NotificationDispatcher:
    return NotificationDispatcher()


def _bind(dispatcher: NotificationDispatcher, **kwargs: Any) -> _FakeSettings:
    settings = _FakeSettings(**kwargs)
    dispatcher.bind(settings)
    return settings


def _fake_apprise(monkeypatch: pytest.MonkeyPatch, **kwargs: Any) -> _FakeAppriseModule:
    module = _FakeAppriseModule(**kwargs)
    monkeypatch.setattr("webui.notifications._apprise_module", lambda: module)
    return module


# -- settings access -------------------------------------------------------


def test_urls_accept_a_list(dispatcher: NotificationDispatcher) -> None:
    _bind(dispatcher, apprise_urls=[" ntfy://a ", "", "tgram://b/c"])
    assert dispatcher.urls() == ["ntfy://a", "tgram://b/c"]


def test_urls_accept_a_multiline_string(dispatcher: NotificationDispatcher) -> None:
    _bind(dispatcher, apprise_urls="ntfy://a\n\n  tgram://b/c  \n")
    assert dispatcher.urls() == ["ntfy://a", "tgram://b/c"]


def test_unbound_dispatcher_is_not_configured(
    dispatcher: NotificationDispatcher,
) -> None:
    assert dispatcher.urls() == []
    assert dispatcher.configured() is False
    assert dispatcher.name() == ""


def test_event_toggles_default_on_and_can_be_disabled(
    dispatcher: NotificationDispatcher,
) -> None:
    _bind(dispatcher)
    assert dispatcher.enabled_for("drop_claimed") is True
    assert dispatcher.enabled_for("shutdown") is True
    _bind(dispatcher, notify_drop_claimed=False)
    assert dispatcher.enabled_for("drop_claimed") is False


# -- queuing ---------------------------------------------------------------


def test_send_ignores_unconfigured_targets(
    dispatcher: NotificationDispatcher, monkeypatch: pytest.MonkeyPatch
) -> None:
    _bind(dispatcher)
    calls: list[Any] = []
    monkeypatch.setattr(
        "webui.notifications._start_daemon", lambda *a, **k: calls.append((a, k))
    )
    assert dispatcher.send("drop_claimed", "t", "b") is False
    assert calls == []


def test_send_ignores_disabled_events(
    dispatcher: NotificationDispatcher, monkeypatch: pytest.MonkeyPatch
) -> None:
    _bind(dispatcher, apprise_urls=["ntfy://a"], notify_drop_claimed=False)
    calls: list[Any] = []
    monkeypatch.setattr(
        "webui.notifications._start_daemon", lambda *a, **k: calls.append((a, k))
    )
    assert dispatcher.send("drop_claimed", "t", "b") is False
    assert calls == []


def test_send_runs_delivery_on_a_named_daemon_thread(
    dispatcher: NotificationDispatcher, monkeypatch: pytest.MonkeyPatch
) -> None:
    _bind(dispatcher, apprise_urls=["ntfy://a"])
    started: list[tuple[Any, tuple, str]] = []

    def _fake_start(target, *, args=(), name):  # type: ignore[no-untyped-def]
        started.append((target, args, name))

    monkeypatch.setattr("webui.notifications._start_daemon", _fake_start)
    assert dispatcher.send("drop_claimed", "Drop", "body") is True
    assert len(started) == 1
    target, args, name = started[0]
    assert name == "tdm-notification"
    assert args == ("Drop", "body", "")
    assert target == dispatcher._deliver_and_log


def test_send_block_delivers_inline(
    dispatcher: NotificationDispatcher, monkeypatch: pytest.MonkeyPatch
) -> None:
    _bind(dispatcher, apprise_urls=["ntfy://a"])
    delivered: list[tuple[str, str, str]] = []
    monkeypatch.setattr(
        dispatcher,
        "deliver",
        lambda title, body, *, thumbnail_url="": delivered.append(
            (title, body, thumbnail_url)
        )
        or (True, "ok"),
    )
    monkeypatch.setattr(
        "webui.notifications._start_daemon",
        lambda *a, **k: pytest.fail("block=True must not spawn a thread"),
    )
    assert (
        dispatcher.send(
            "shutdown",
            "Stopping",
            "bye",
            thumbnail_url="https://img/thumb.png",
            block=True,
        )
        is True
    )
    assert delivered == [("Stopping", "bye", "https://img/thumb.png")]


def test_notification_name_prefixes_the_title(
    dispatcher: NotificationDispatcher,
) -> None:
    _bind(dispatcher, notification_name="TDM 1")
    assert dispatcher._titled("Drop claimed") == "[TDM 1] Drop claimed"
    _bind(dispatcher)
    assert dispatcher._titled("Drop claimed") == "Drop claimed"


def test_notification_name_that_looks_like_a_url_is_ignored(
    dispatcher: NotificationDispatcher,
) -> None:
    _bind(
        dispatcher,
        notification_name="https://discord.com/api/webhooks/1/token",
    )
    assert dispatcher.name() == ""
    assert dispatcher._titled("Drop claimed") == "Drop claimed"


# -- Discord URL helpers ---------------------------------------------------


def test_normalize_discord_url_converts_a_standard_webhook() -> None:
    url = normalize_discord_url(
        "https://discord.com/api/webhooks/123/token?thread_id=456",
        botname="Twitch Drops Miner",
        avatar_url="https://example.com/a.png",
        embed=True,
        footer=False,
        fields=True,
    )
    assert url.startswith("discord://Twitch%20Drops%20Miner@123/token?")
    assert "format=markdown" in url
    assert "footer=no" in url
    assert "fields=yes" in url
    assert "thread=456" in url
    assert "avatar_url=https%3A%2F%2Fexample.com%2Fa.png" in url


def test_prepare_discord_target_forces_the_fixed_presentation() -> None:
    url = prepare_discord_target(
        "https://discord.com/api/webhooks/123/token", botname="My Bot"
    )
    assert url.startswith("discord://My%20Bot@123/token?")
    assert "format=markdown" in url
    assert "fields=yes" in url
    assert "footer=no" in url
    assert "avatar_url=https%3A%2F%2Fraw.githubusercontent.com" in url


def test_prepare_discord_target_uses_the_saved_bot_name() -> None:
    url = prepare_discord_target("discord://Saved%20Name@123/token")
    assert url.startswith("discord://Saved%20Name@123/token?")


def test_normalize_discord_url_clears_optional_values() -> None:
    url = normalize_discord_url(
        "https://discordapp.com/api/webhooks/123/token",
        botname="",
        avatar_url="",
        embed=False,
        footer=False,
        fields=True,
    )
    assert url.startswith("discord://123/token?")
    assert "avatar_url" not in url
    assert "format=text" in url


def test_normalize_discord_url_leaves_other_services_alone() -> None:
    assert normalize_discord_url("ntfy://topic", embed=True) == "ntfy://topic"
    assert prepare_discord_target("ntfy://topic") == "ntfy://topic"


# -- Discord embed colour --------------------------------------------------


def test_embed_color_is_the_project_accent() -> None:
    assert DISCORD_EMBED_COLOR == "#7d46ff"


def test_apply_embed_color_overrides_the_discord_accent() -> None:
    pytest.importorskip("apprise.plugins.discord")
    from apprise.plugins.discord import NotifyDiscord

    original = NotifyDiscord.color
    try:
        apply_embed_color(DISCORD_EMBED_COLOR)
        plugin = object.__new__(NotifyDiscord)
        assert plugin.color(None, int) == 0x7D46FF
        assert plugin.color(None) == "#7d46ff"
    finally:
        NotifyDiscord.color = original  # type: ignore[method-assign]


# -- synchronous delivery --------------------------------------------------


def test_deliver_adds_every_url_and_notifies(
    dispatcher: NotificationDispatcher, monkeypatch: pytest.MonkeyPatch
) -> None:
    _bind(dispatcher, apprise_urls=["ntfy://a", "tgram://b/c"])
    module = _fake_apprise(monkeypatch)
    ok, detail = dispatcher.deliver("Title", "Body")
    assert ok is True
    assert "2 target" in detail
    assert module.instances[0].added == ["ntfy://a", "tgram://b/c"]
    assert module.instances[0].sent == [("Title", "Body")]


def test_deliver_passes_the_thumbnail_to_apprise_and_clears_it(
    dispatcher: NotificationDispatcher, monkeypatch: pytest.MonkeyPatch
) -> None:
    _bind(dispatcher, apprise_urls=["ntfy://a"])
    module = _fake_apprise(monkeypatch)
    ok, _detail = dispatcher.deliver(
        "Title", "Body", thumbnail_url="https://img/thumb.png"
    )
    assert ok is True
    assert module.instances[0].thumbnails == ["https://img/thumb.png"]
    # The next delivery must not inherit the previous image.
    assert _embed_thumbnail.get() == ""


def test_apply_embed_thumbnail_adds_the_top_right_image() -> None:
    payload = {
        "embeds": [
            {
                "title": "Title",
                "fields": [{"name": "Game", "value": "Hades II"}],
            }
        ]
    }
    _apply_embed_thumbnail(payload, "https://img/thumb.png")
    assert payload["embeds"][0]["thumbnail"] == {"url": "https://img/thumb.png"}
    assert payload["embeds"][0]["fields"]  # fields survive


def test_apply_embed_thumbnail_is_a_noop_without_embeds() -> None:
    for payload in ({}, {"content": "hi"}, {"embeds": []}, None):
        _apply_embed_thumbnail(payload, "https://img/thumb.png")
    assert True


def test_deliver_applies_discord_defaults_to_saved_targets(
    dispatcher: NotificationDispatcher, monkeypatch: pytest.MonkeyPatch
) -> None:
    _bind(
        dispatcher,
        apprise_urls=["discord://123/token"],
        discord_bot_name="My Bot",
    )
    module = _fake_apprise(monkeypatch)
    ok, _detail = dispatcher.deliver("Title", "Body")
    assert ok is True
    added = module.instances[0].added[0]
    assert added.startswith("discord://My%20Bot@123/token?")
    assert "format=markdown" in added
    assert "fields=yes" in added
    assert "footer=no" in added


def test_deliver_skips_invalid_urls(
    dispatcher: NotificationDispatcher, monkeypatch: pytest.MonkeyPatch
) -> None:
    _bind(dispatcher, apprise_urls=["invalid://nope", "ntfy://a"])
    module = _fake_apprise(monkeypatch)
    ok, detail = dispatcher.deliver("Title", "Body")
    assert ok is True
    assert "1 target" in detail
    assert module.instances[0].added == ["ntfy://a"]


def test_deliver_fails_when_no_url_is_valid(
    dispatcher: NotificationDispatcher, monkeypatch: pytest.MonkeyPatch
) -> None:
    _bind(dispatcher, apprise_urls=["invalid://nope"])
    _fake_apprise(monkeypatch)
    ok, detail = dispatcher.deliver("Title", "Body")
    assert ok is False
    assert "None of the configured" in detail


def test_deliver_reports_transport_failure(
    dispatcher: NotificationDispatcher, monkeypatch: pytest.MonkeyPatch
) -> None:
    _bind(dispatcher, apprise_urls=["ntfy://a"])
    _fake_apprise(monkeypatch, delivered=False)
    ok, detail = dispatcher.deliver("Title", "Body")
    assert ok is False
    assert "could not deliver" in detail


def test_deliver_without_apprise_installed(
    dispatcher: NotificationDispatcher, monkeypatch: pytest.MonkeyPatch
) -> None:
    _bind(dispatcher, apprise_urls=["ntfy://a"])
    monkeypatch.setattr("webui.notifications._apprise_module", lambda: None)
    ok, detail = dispatcher.deliver("Title", "Body")
    assert ok is False
    assert "Apprise package is not installed" in detail


def test_deliver_wraps_a_crashing_transport(
    dispatcher: NotificationDispatcher, monkeypatch: pytest.MonkeyPatch
) -> None:
    _bind(dispatcher, apprise_urls=["ntfy://a"])

    class _Broken:
        def Apprise(self):  # noqa: N802
            raise RuntimeError("boom")

    monkeypatch.setattr("webui.notifications._apprise_module", lambda: _Broken())
    ok, detail = dispatcher.deliver("Title", "Body")
    assert ok is False
    assert "RuntimeError: boom" in detail


# -- test button -----------------------------------------------------------


def test_test_requires_a_target(dispatcher: NotificationDispatcher) -> None:
    _bind(dispatcher)
    ok, detail = dispatcher.test()
    assert ok is False
    assert "Add at least one" in detail


def test_test_delivers_a_probe_with_the_name(
    dispatcher: NotificationDispatcher, monkeypatch: pytest.MonkeyPatch
) -> None:
    _bind(dispatcher, apprise_urls=["ntfy://a"], notification_name="TDM 1")
    module = _fake_apprise(monkeypatch)
    ok, detail = dispatcher.test()
    assert ok is True
    assert module.instances[0].sent == [
        ("[TDM 1] Test notification", "If you can read this, Apprise delivery works.")
    ]


# -- helpers ---------------------------------------------------------------


def test_redact_url_hides_credentials() -> None:
    assert redact_url("discord://123456/secret-token") == "discord://..."
    assert redact_url("tgram://bot-token/chat-id") == "tgram://..."
    assert redact_url("not a url") == "<invalid>"


def test_validate_urls_splits_valid_and_invalid(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _fake_apprise(monkeypatch)
    valid, invalid = validate_urls(["ntfy://a", "invalid://nope", ""])
    assert valid == ["ntfy://a"]
    assert invalid == ["invalid://nope"]


def test_validate_urls_without_apprise_trusts_the_input(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("webui.notifications._apprise_module", lambda: None)
    valid, invalid = validate_urls(["ntfy://a"])
    assert valid == ["ntfy://a"]
    assert invalid == []


# -- patches ---------------------------------------------------------------


def _load_patches():
    """
    Import ``webui.patches`` the way ``main_webui.py`` does.

    ``patches`` imports ``twitch``, which needs ``gui.GUIManager`` and
    ``websocket.WebsocketPool`` at import time. The WebUI entry point installs
    a stub gui module first so tkinter (and Pillow) are never loaded; do the
    same here, and extend the websocket stub from ``conftest`` so the project
    ``websocket.py`` is not pulled in through pytest's module collision.
    """
    import sys
    import types

    import webui

    websocket = sys.modules.setdefault("websocket", types.ModuleType("websocket"))
    if not hasattr(websocket, "WebsocketPool"):
        websocket.WebsocketPool = object  # type: ignore[attr-defined]
    if "gui" not in sys.modules:
        stub = types.ModuleType("gui")
        stub.GUIManager = webui.WebUIManager  # type: ignore[attr-defined]
        sys.modules["gui"] = stub
    import webui.patches as patches

    return patches


def test_patches_register_notification_settings() -> None:
    import settings as settings_module

    _load_patches()

    defaults = settings_module.default_settings
    assert defaults["apprise_urls"] == []  # type: ignore[typeddict-item]
    assert defaults["notification_name"] == ""  # type: ignore[typeddict-item]
    assert defaults["discord_bot_name"] == DISCORD_DEFAULT_BOT_NAME  # type: ignore[typeddict-item]
    for key in EVENT_KEYS:
        assert defaults[f"notify_{key}"] is True  # type: ignore[typeddict-item]


def test_claim_wrapper_notifies_on_campaign_completion(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import webui.notifications as notifications_module

    patches = _load_patches()

    campaign = SimpleNamespace(
        name="Hades II",
        finished=False,
        image_url="https://img/box.jpg",
    )

    async def _fake_claim(self) -> bool:
        campaign.finished = True
        return True

    sent: list[tuple[tuple, dict]] = []
    monkeypatch.setattr(patches, "_original_timed_drop_claim", _fake_claim)
    monkeypatch.setattr(
        notifications_module.notifications,
        "send",
        lambda *args, **kwargs: sent.append((args, kwargs)),
    )
    assert asyncio.run(patches._timed_drop_claim(SimpleNamespace(campaign=campaign)))
    assert sent == [
        (
            (
                "campaign_complete",
                "Campaign completed",
                "Hades II is now fully claimed.",
            ),
            {"thumbnail_url": "https://img/box.jpg"},
        )
    ]


def test_claim_wrapper_exposes_the_drop_only_while_claiming(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    patches = _load_patches()
    drop = SimpleNamespace(campaign=SimpleNamespace(name="Hades II", finished=False))
    seen: list[object] = []

    async def _fake_claim(self) -> bool:  # type: ignore[no-untyped-def]
        seen.append(patches.current_drop.get())
        return True

    monkeypatch.setattr(patches, "_original_timed_drop_claim", _fake_claim)
    assert asyncio.run(patches._timed_drop_claim(drop)) is True
    assert seen == [drop]
    assert patches.current_drop.get() is None


def test_claim_wrapper_stays_quiet_when_already_finished(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import webui.notifications as notifications_module

    patches = _load_patches()

    campaign = SimpleNamespace(name="Hades II", finished=True)

    async def _fake_claim(self) -> bool:
        return True

    sent: list[Any] = []
    monkeypatch.setattr(patches, "_original_timed_drop_claim", _fake_claim)
    monkeypatch.setattr(
        notifications_module.notifications,
        "send",
        lambda *args, **kwargs: sent.append(args),
    )
    assert asyncio.run(patches._timed_drop_claim(SimpleNamespace(campaign=campaign)))
    assert sent == []


def test_stream_lookup_remembers_the_streamer_avatar() -> None:
    patches = _load_patches()

    class _Settings:
        available_drops_check = False

    channel = SimpleNamespace(
        id=987654321,
        _twitch=SimpleNamespace(settings=_Settings()),
    )
    data = {
        "profileImageURL": "https://img/pfp-300x300.png",
        "stream": {"id": 123, "viewersCount": 12},
        "broadcastSettings": {"game": None, "title": "hi"},
    }
    patches._channel.Stream.from_get_stream(channel, data)
    assert (
        patches.channel_profile_image(channel)
        == "https://img/pfp-300x300.png"
    )


def test_claim_wrapper_skips_already_claimed_drop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    patches = _load_patches()

    calls: list[str] = []

    async def _fake_claim(self) -> bool:
        calls.append("claim")
        return True

    monkeypatch.setattr(patches, "_original_timed_drop_claim", _fake_claim)
    drop = SimpleNamespace(
        campaign=SimpleNamespace(finished=False),
        is_claimed=True,
        claim_id="user#campaign#already-claimed",
    )

    assert asyncio.run(patches._timed_drop_claim(drop))
    assert calls == []


def test_claim_wrapper_skips_replayed_claim(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    patches = _load_patches()
    monkeypatch.setattr(patches, "_CLAIMED_DROPS_PATH", tmp_path / "claimed.json")

    calls: list[str] = []

    async def _fake_claim(self) -> bool:
        calls.append("claim")
        return True

    monkeypatch.setattr(patches, "_original_timed_drop_claim", _fake_claim)
    campaign = SimpleNamespace(finished=False)

    first = SimpleNamespace(
        campaign=campaign, is_claimed=False, claim_id="user#campaign#replayed"
    )
    assert asyncio.run(patches._timed_drop_claim(first))
    assert calls == ["claim"]

    # Inventory refetch creates a new object that Twitch still reports as
    # unclaimed; the replayed drop-claim event must not notify again.
    replayed = SimpleNamespace(
        campaign=campaign, is_claimed=False, claim_id="user#campaign#replayed"
    )
    assert asyncio.run(patches._timed_drop_claim(replayed))
    assert calls == ["claim"]
    assert replayed.is_claimed is True


def test_claimed_drop_ledger_survives_reload(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    patches = _load_patches()
    ledger = tmp_path / "claimed.json"
    monkeypatch.setattr(patches, "_CLAIMED_DROPS_PATH", ledger)
    monkeypatch.setattr(patches, "_claimed_drop_keys", set())

    async def _fake_claim(self) -> bool:
        return True

    monkeypatch.setattr(patches, "_original_timed_drop_claim", _fake_claim)
    drop = SimpleNamespace(
        campaign=SimpleNamespace(finished=True),
        is_claimed=False,
        claim_id="user#campaign#persisted",
    )
    assert asyncio.run(patches._timed_drop_claim(drop))

    assert json.loads(ledger.read_text(encoding="utf-8")) == [
        "user#campaign#persisted"
    ]

    # Simulate a restart: the in-memory set is rebuilt from the file.
    monkeypatch.setattr(patches, "_claimed_drop_keys", set())
    assert patches._load_claimed_drop_keys() == {"user#campaign#persisted"}


def test_notification_wrapper_ignores_deleted_notifications(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from exceptions import GQLException

    patches = _load_patches()
    calls: list[tuple[Any, ...]] = []

    async def _fake(self, user_id, message):  # type: ignore[no-untyped-def]
        calls.append((user_id, message))
        raise GQLException(
            "[{'message': 'notification not found', 'path': ['deleteNotification']}]"
        )

    monkeypatch.setattr(patches, "_original_process_notifications", _fake)
    asyncio.run(
        patches._process_notifications(
            SimpleNamespace(), 1, {"type": "create-notification"}
        )
    )
    assert calls == [(1, {"type": "create-notification"})]


def test_notification_wrapper_propagates_other_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from exceptions import GQLException

    patches = _load_patches()

    async def _fake(self, user_id, message):  # type: ignore[no-untyped-def]
        raise GQLException("[{'message': 'service error'}]")

    monkeypatch.setattr(patches, "_original_process_notifications", _fake)
    with pytest.raises(GQLException):
        asyncio.run(patches._process_notifications(SimpleNamespace(), 1, {}))


