"""
Fork-specific translations for the WebUI.

Imported for its side effects: merges fork strings into the Translator and
wraps ``set_language`` so ``webui/lang/<language>.json`` overrides are applied
on language switch.
"""

from __future__ import annotations

import copy
import json
from typing import Any

import translate as _translate
from constants import DEFAULT_LANG, IS_PACKAGED, _resource_path
from utils import json_save

# Source of truth for fork-specific strings.  In dev mode this is written to
# webui/lang/English.json so translators can copy it as a template.  At runtime
# it is deep-merged into the Translator so individual upstream keys (e.g.
# gui.*) can be overridden without wiping out siblings.  For other languages,
# set_language's json_load fills missing keys from the patched default
# translation (English fallback); we wrap set_language so
# webui/lang/<language>.json overrides are applied on top.
default_webui_translation: dict[str, Any] = {
    "webui": {
        "settings": {
            "advanced": {
                "priority_link_override": "Mine unlinked games from the Priority List: "
            },
            "general": {"language": "Language: ", "invalid_proxy": "Invalid proxy URL"},
            "notifications": {
                "title": "Notifications",
                "hint": "Send notifications through Apprise: add one URL per target "
                "(discord://, tgram://, ntfy://, gotify://, mailto:// ...). "
                "Delivery is outbound only.",
                "urls": "Apprise URLs",
                "add": "Add target",
                "remove": "Remove target",
                "docs": "Supported services",
                "status_empty": "No targets configured yet.",
                "status_configured": "{count} valid target(s) configured.",
                "status_invalid": "Unrecognised URL(s): {urls}",
                "apprise_missing": "The Apprise package is not installed in this build.",
                "name": "Notification name",
                "name_is_url": "That looks like an Apprise URL. Add it under Apprise URLs instead.",
                "discord_options": "Discord options (optional)",
                "discord_hint": "Paste a normal https://discord.com/api/webhooks/... link; it is converted to an Apprise discord:// URL automatically. Embeds use a fixed purple accent.",
                "bot_name": "Bot name (optional)",
                "avatar_url": "Avatar URL (optional)",
                "embed": "Embed messages",
                "fields": "Use fields (## sections)",
                "fields_hint": "Use ## headings in the message to create separate embed fields.",
                "save": "Save target",
                "cancel": "Cancel",
                "edit": "Edit target",
                "already_configured": "That target is already configured.",
                "events": "Notify me when",
                "event_drop_claimed": "A drop is claimed",
                "event_campaign_complete": "A campaign is completed",
                "event_channel_switch": "The watched channel changes",
                "event_fatal_error": "The miner stops with an error",
                "event_startup": "The miner starts",
                "event_shutdown": "The miner stops",
                "test": "Send test notification",
            },
        },
        "help": {
            "about": "About",
            "created_by": "Application created by:",
            "repository": "Repository:",
            "version": "Version:",
            "donate": "Donate:",
            "donate_text": "If you like the application and found it useful, please consider donating to DevilXD to support them!",
        },
        "auth": {
            "create_account": "Create an admin account",
            "username": "Username",
            "password": "Password",
            "confirm_password": "Confirm password",
            "username_required": "Username Required",
            "password_required": "Password Required",
            "password_mismatch": "Password Mismatch",
            "register": "Register",
            "sign_in": "Sign in",
        },
        "login": {
            "logout": "Logout",
            "browser_title": "Twitch login",
            "browser_login": "Browser login",
            "starting_browser": "Starting browser…",
            "show_browser": "Show login browser",
            "close_view": "Close view",
            "cancel_browser": "Cancel login",
        },
        "inventory": {"no_campaigns": "No campaigns match the current filters."},
        "game_list": {
            "no_campaigns": '"{name}" has no active drop campaigns.',
            "add_anyway": "Add it anyway?",
            "cancel": "Cancel",
            "add": "Add",
        },
        "status": {"name": "Status:"},
    }
}

_WEBUI_LANG_DIR = _resource_path("webui/lang")


def _deep_merge_into(dst: dict[str, Any], src: dict[str, Any]) -> None:
    for k, v in src.items():
        if k in dst and isinstance(dst[k], dict) and isinstance(v, dict):
            _deep_merge_into(dst[k], v)
        else:
            dst[k] = v


def _deep_merge(dst: dict[str, Any], src: dict[str, Any]) -> dict[str, Any]:
    """Non-destructive deep merge; *src* wins. Returns a new dict."""
    result = copy.deepcopy(dst)
    _deep_merge_into(result, src)
    return result


# In dev mode, write the English template so translators can copy it.
if not IS_PACKAGED:
    _WEBUI_LANG_DIR.mkdir(parents=True, exist_ok=True)
    json_save(
        _WEBUI_LANG_DIR / f"{DEFAULT_LANG}.json", default_webui_translation, sort=True
    )

# Merge fork strings into the live Translator and default_translation.
_deep_merge_into(_translate.default_translation, default_webui_translation)  # type: ignore[arg-type]
_deep_merge_into(_translate._._translation, default_webui_translation)  # type: ignore[arg-type]

_original_set_language = _translate.Translator.set_language


def _set_language(self: Any, language: str) -> None:
    _original_set_language(self, language)
    _lang_path = _WEBUI_LANG_DIR / f"{language}.json"
    if _lang_path.exists():
        with _lang_path.open(encoding="utf-8") as _f:
            # Non-destructive merge: json_load's merge_json copies references from
            # default_translation into self._translation, so an in-place merge
            # would corrupt default_translation. _deep_merge returns a new dict.
            self._translation = _deep_merge(  # type: ignore[assignment, arg-type]
                self._translation, json.load(_f)
            )


setattr(_translate.Translator, "set_language", _set_language)
