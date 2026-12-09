"""
WebUI-only monkey-patches that extend core classes without editing them.

Imported once from ``main_webui.py`` after the core modules are loaded, so the
fork keeps its diff against upstream minimal.
"""

from __future__ import annotations

import contextvars
import json
import os
from typing import Any

import channel as _channel
import settings as _settings
import inventory as _inventory
import twitch as _twitch
from constants import CONFIG_PATH as _CONFIG_PATH
from exceptions import GQLException as _GQLException

import webui.translations  # noqa
from webui.notifications import DISCORD_DEFAULT_BOT_NAME

_settings.default_settings["priority_link_override"] = False  # type: ignore[typeddict-unknown-key]


def _priority_link_override_get(self) -> bool:
    """
    True when the user has enabled the advanced "priority link override"
    setting and explicitly added this (unlinked) game to the Priority List.

    This does not change Twitch's reported account-link state; Twitch may
    still refuse to award drops for a campaign the account isn't linked to.
    """
    return (
        self._twitch.settings.priority_link_override
        and not self.linked
        and self.game.name in self._twitch.settings.priority
    )


setattr(
    _inventory.DropsCampaign,
    "priority_link_override",
    property(_priority_link_override_get),
)


def _eligible_get(self) -> bool:
    return _original_eligible(self) or (
        not self.has_badge_or_emote and self.priority_link_override
    )


_original_eligible = _inventory.DropsCampaign.__dict__["eligible"].fget

setattr(
    _inventory.DropsCampaign,
    "eligible",
    property(_eligible_get),
)


# ---------------------------------------------------------------------------
# Outbound notification settings and hooks
#
# Delivery is Apprise-only, so the fork stores a list of URLs instead of
# per-service credentials. Secrets default to empty: nothing is sent until the
# user supplies a target. The per-event toggles default to on so adding a
# target starts delivering without a second trip through the UI.
# ---------------------------------------------------------------------------

_settings.default_settings["apprise_urls"] = []  # type: ignore[typeddict-unknown-key]
_settings.default_settings["notification_name"] = ""  # type: ignore[typeddict-unknown-key]
_settings.default_settings["discord_bot_name"] = DISCORD_DEFAULT_BOT_NAME  # type: ignore[typeddict-unknown-key]

# The claim wrapper below records the drop currently being claimed. The tray
# notification runs inside that claim, so it can attach the reward image.
current_drop: contextvars.ContextVar[Any] = contextvars.ContextVar(
    "tdm_current_drop", default=None
)

for _event in (
    "drop_claimed",
    "campaign_complete",
    "channel_switch",
    "fatal_error",
    "startup",
    "shutdown",
):
    _settings.default_settings[f"notify_{_event}"] = True  # type: ignore[typeddict-unknown-key]

del _event


# Campaign completion is only observable from the claim that consumes the last
# drop, so compare ``finished`` before and after. Wrapping rather than editing
# core keeps this WebUI-only.
_original_timed_drop_claim = _inventory.TimedDrop.claim

# Drop objects are rebuilt on every inventory fetch, and Twitch may keep
# reporting a just-claimed drop as unclaimed for a while (notably after a
# campaign ends). Without a memory, a replayed drop-claim event, an inventory
# refresh, or a container restart claims the drop again, printing and notifying
# "Mined Drop" every time. The ledger is persisted in the config folder so a
# restart stays quiet too. Keys are claim ids, which include the user id, so
# another account can still claim the same drop.
_CLAIMED_DROPS_PATH = _CONFIG_PATH / "webui_claimed_drops.json"


def _load_claimed_drop_keys() -> set[str]:
    try:
        data = json.loads(_CLAIMED_DROPS_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    if not isinstance(data, list):
        return set()
    return {str(key) for key in data}


_claimed_drop_keys: set[str] = _load_claimed_drop_keys()


def _remember_claimed_drop(key: str) -> None:
    _claimed_drop_keys.add(key)
    try:
        _CLAIMED_DROPS_PATH.parent.mkdir(parents=True, exist_ok=True)
        temp_path = _CLAIMED_DROPS_PATH.with_suffix(".tmp")
        temp_path.write_text(
            json.dumps(sorted(_claimed_drop_keys), indent=2), encoding="utf-8"
        )
        temp_path.replace(_CLAIMED_DROPS_PATH)
    except OSError:
        # A read-only config folder must not break claiming.
        pass


def _drop_claim_key(drop) -> str | None:  # type: ignore[no-untyped-def]
    claim_id = getattr(drop, "claim_id", None)
    if claim_id:
        return str(claim_id)
    drop_id = getattr(drop, "id", None)
    if not drop_id:
        return None
    campaign_id = getattr(getattr(drop, "campaign", None), "id", None)
    return f"{campaign_id}#{drop_id}" if campaign_id else str(drop_id)


async def _timed_drop_claim(self):  # type: ignore[no-untyped-def]
    key = _drop_claim_key(self)
    if getattr(self, "is_claimed", False) or (
        key is not None and key in _claimed_drop_keys
    ):
        # Upstream reports success for an already-claimed drop, which would
        # print and notify a second time. Stay silent instead.
        self.is_claimed = True
        return True
    campaign = getattr(self, "campaign", None)
    finished_before = bool(getattr(campaign, "finished", False))
    token = current_drop.set(self)
    try:
        claimed = await _original_timed_drop_claim(self)
    finally:
        current_drop.reset(token)
    if claimed and key is not None:
        _remember_claimed_drop(key)
    if (
        claimed
        and campaign is not None
        and not finished_before
        and getattr(campaign, "finished", False)
    ):
        try:
            from .notifications import notifications

            notifications.send(
                "campaign_complete",
                "Campaign completed",
                f"{getattr(campaign, 'name', 'Unknown campaign')} "
                "is now fully claimed.",
                thumbnail_url=str(getattr(campaign, "image_url", "") or ""),
            )
        except Exception:
            # A notification failure must never break the claim path.
            pass
    return claimed


_inventory.TimedDrop.claim = _timed_drop_claim  # type: ignore[method-assign]


# Twitch removes its own drop-confirmation notification once a drop is claimed.
# A replayed event, or a claim made in another session, can make the miner try
# to delete a notification that is already gone. That raises GQL
# "notification not found" and would end the notification task, leaving the
# rest of the session without drop-claim updates. Ignore exactly that case.
_original_process_notifications = _twitch.Twitch.process_notifications


async def _process_notifications(self, user_id, message):  # type: ignore[no-untyped-def]
    try:
        await _original_process_notifications(self, user_id, message)
    except _GQLException as exc:
        if "notification not found" not in str(exc):
            raise


_twitch.Twitch.process_notifications = _process_notifications  # type: ignore[method-assign]


# ---------------------------------------------------------------------------
# Streamer avatars for channel-switch notifications
#
# The stream lookup already returns ``profileImageURL``; keep it keyed by
# channel id so the switch notification can show the streamer's picture in the
# embed's top-right corner without another request.
# ---------------------------------------------------------------------------

_channel_profile_images: dict[int, str] = {}


def channel_profile_image(channel: object) -> str:
    """Best-known Twitch profile image for *channel*, or an empty string."""
    return _channel_profile_images.get(int(getattr(channel, "id", 0)), "")


_original_from_get_stream = _channel.Stream.from_get_stream.__func__


def _from_get_stream_capture(cls, channel, channel_data):  # type: ignore[no-untyped-def]
    url = (channel_data or {}).get("profileImageURL")
    if url:
        _channel_profile_images[int(channel.id)] = str(url)
    return _original_from_get_stream(cls, channel, channel_data)


_channel.Stream.from_get_stream = classmethod(_from_get_stream_capture)


_original_from_directory = _channel.Channel.from_directory.__func__


def _from_directory_capture(cls, twitch, data, **kwargs):  # type: ignore[no-untyped-def]
    channel = _original_from_directory(cls, twitch, data, **kwargs)
    broadcaster = (data or {}).get("broadcaster") or {}
    url = broadcaster.get("profileImageURL")
    if url:
        _channel_profile_images[int(channel.id)] = str(url)
    return channel


_channel.Channel.from_directory = classmethod(_from_directory_capture)


if os.environ.get("WEBUI_TWITCH_LOGIN", "android-browser") == "android-browser":
    from webui.browser_login import first_to_complete

    _upstream_browser_login = _twitch._AuthState._browser_login

    async def _android_browser_login(self) -> str:
        return await self._twitch.gui.login.ask_browser_login(
            lambda: _upstream_browser_login(self)
        )

    _twitch._AuthState._browser_login = _android_browser_login
    _twitch.first_to_complete = first_to_complete
else:
    _twitch._AuthState._browser_login = _twitch._AuthState._oauth_login
