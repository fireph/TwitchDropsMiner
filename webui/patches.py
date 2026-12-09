"""
WebUI-only monkey-patches that extend core classes without editing them.

Imported once from ``main_webui.py`` after the core modules are loaded, so the
fork keeps its diff against upstream minimal.
"""

from __future__ import annotations

import settings as _settings
import inventory as _inventory

import webui.translations  # noqa
from webui.login_mode import (
    browser_login_enabled,
    device_code_login,
    login_client_type,
)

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


if browser_login_enabled():
    import twitch as _twitch

    from webui.browser_login import first_to_complete

    _upstream_browser_login = _twitch._AuthState._browser_login

    async def _android_browser_login(self) -> str:
        return await self._twitch.gui.login.ask_browser_login(
            lambda: _upstream_browser_login(self)
        )

    _twitch._AuthState._browser_login = _android_browser_login
    _twitch.first_to_complete = first_to_complete
elif device_code_login():
    # Twitch's /oauth2/device endpoint rejects the ANDROID_APP client id and
    # the resulting token is bound to the client that requested it, so the
    # Smart Box client has to be used for the whole session. This branch only
    # runs when the device-code flow was explicitly selected; the default
    # client type remains ANDROID_APP.
    import twitch as _twitch

    _twitch._AuthState._browser_login = _twitch._AuthState._oauth_login

    _upstream_twitch_init = _twitch.Twitch.__init__

    def _device_code_twitch_init(self, settings) -> None:
        _upstream_twitch_init(self, settings)
        self._client_type = login_client_type()

    _twitch.Twitch.__init__ = _device_code_twitch_init  # type: ignore[method-assign]
