"""
Outbound notifications for the WebUI.

Delivery goes through `Apprise <https://github.com/caronc/apprise>`_, so a
single configuration speaks to Discord, Telegram, ntfy, Gotify, Matrix, Slack,
mail and dozens of other services. There is deliberately no service-specific
code here: adding a target means adding an Apprise URL, not a new transport.

Apprise is outbound-only. Anything two-way (changing the watched stream, asking
for status) belongs in the authenticated HTTP API, which a small external bridge
can poll or call.

Delivery runs on a background thread so a slow or dead target can never stall
the miner's main loop. Failures are logged and swallowed for the same reason.
"""

from __future__ import annotations

import logging
import threading
import urllib.parse
from typing import Any, Iterable

logger = logging.getLogger(__name__)

# Discord webhook links are pasted as https://discord.com/api/webhooks/...
# but Apprise only accepts the discord:// scheme. These hosts are the ones
# Discord uses for webhooks.
DISCORD_WEBHOOK_HOSTS = frozenset(
    {
        "discord.com",
        "discordapp.com",
        "ptb.discord.com",
        "canary.discord.com",
    }
)

# Optional defaults for the Discord notification controls. The avatar is the
# project icon; users can clear either field to keep the webhook's own
# name/avatar instead.
DISCORD_DEFAULT_BOT_NAME = "Twitch Drops Miner"
DISCORD_DEFAULT_AVATAR_URL = (
    "https://raw.githubusercontent.com/fireph/TwitchDropsMiner/master/"
    "appimage/pickaxe.png"
)

_TRUTHY_VALUES = frozenset({"1", "true", "yes", "on", "y"})

# Apprise derives Discord embed colours from the notification type; this is
# the fixed accent used instead, so cards match the project's purple.
DISCORD_EMBED_COLOR = "#7d46ff"

# Events a user can opt into individually. The same names back the
# ``notify_<event>`` settings keys.
EVENT_KEYS: tuple[str, ...] = (
    "drop_claimed",
    "campaign_complete",
    "channel_switch",
    "fatal_error",
    "startup",
    "shutdown",
)

DEFAULT_TITLE = "Twitch Drops Miner"


def _apprise_module() -> Any | None:
    """Import Apprise lazily so the WebUI still starts without it installed."""
    try:
        import apprise  # type: ignore[import-not-found]
    except ImportError:
        return None
    return apprise


def apprise_available() -> bool:
    """True when the Apprise package can be imported."""
    return _apprise_module() is not None


def apply_embed_color(hex_color: str) -> None:
    """
    Make Apprise's Discord embeds use *hex_color* on the left edge.

    Apprise derives the accent from the notification type, so INFO deliveries
    are always blue. Its only override is a complete payload template, which
    also disables the ``##`` section-to-field conversion this project relies
    on. Replacing the plugin's colour hook keeps the fields and applies the
    project's fixed accent.
    """
    try:
        from apprise.plugins.discord import NotifyDiscord  # type: ignore
    except Exception:
        return
    digits = (hex_color or "").strip().lstrip("#")
    if len(digits) != 6:
        return
    try:
        color_int = int(digits, 16)
    except ValueError:
        return

    def color(self, notify_type=None, color_type=None):
        if color_type is int:
            return color_int
        if color_type is tuple:
            return tuple(int(digits[i : i + 2], 16) for i in (0, 2, 4))
        return f"#{digits.lower()}"

    NotifyDiscord.color = color  # type: ignore[method-assign]


def redact_url(url: str) -> str:
    """
    Shorten an Apprise URL for logs so tokens never reach the console.

    Apprise puts credentials in the URL (``discord://id/token``,
    ``tgram://bottoken/chat_id``), so only the scheme is kept.
    """
    try:
        scheme = urllib.parse.urlsplit(url).scheme
    except ValueError:
        return "<invalid>"
    return f"{scheme}://..." if scheme else "<invalid>"


def _clean_urls(urls: Iterable[str] | str) -> list[str]:
    if isinstance(urls, str):
        urls = urls.splitlines()
    return [str(url).strip() for url in urls if str(url).strip()]


def _parse_discord_target(
    url: str,
) -> tuple[str, str, str, list[tuple[str, str]]] | None:
    """
    Split a Discord webhook into ``(webhook_id, token, botname, params)``.

    Accepts the normal ``https://discord.com/api/webhooks/...`` link as well
    as an Apprise ``discord://`` URL. Returns ``None`` for anything else.
    """
    url = (url or "").strip()
    if not url:
        return None
    try:
        split = urllib.parse.urlsplit(url)
    except ValueError:
        return None

    params: list[tuple[str, str]] = []
    botname = ""
    if split.scheme.lower() in {"http", "https"}:
        if (split.hostname or "").lower() not in DISCORD_WEBHOOK_HOSTS:
            return None
        parts = [part for part in split.path.split("/") if part]
        if len(parts) < 4 or parts[0] != "api" or parts[1] != "webhooks":
            return None
        webhook_id, token = parts[2], parts[3]
        params = urllib.parse.parse_qsl(split.query, keep_blank_values=True)
    elif split.scheme.lower() == "discord":
        webhook_id = split.hostname or ""
        token = split.path.lstrip("/")
        if not webhook_id or not token:
            return None
        # "botname" is the URL userinfo; urlsplit does not percent-decode it.
        botname = urllib.parse.unquote(split.username or "")
        params = urllib.parse.parse_qsl(split.query, keep_blank_values=True)
    else:
        return None

    cleaned: list[tuple[str, str]] = []
    for key, value in params:
        key = key.lower()
        # Discord's own query name differs from Apprise's argument.
        if key == "thread_id":
            key = "thread"
        cleaned.append((key, value))
    return webhook_id, token, botname, cleaned


def _discord_bool(params: dict[str, str], key: str, default: bool) -> bool:
    value = params.get(key)
    if value is None:
        return default
    return value.strip().lower() in _TRUTHY_VALUES


def is_discord_target(url: str) -> bool:
    """True when *url* is a Discord webhook in either accepted form."""
    return _parse_discord_target(url) is not None


def normalize_discord_url(
    url: str,
    *,
    botname: str | None = None,
    avatar_url: str | None = None,
    embed: bool | None = None,
    footer: bool | None = None,
    fields: bool | None = None,
) -> str:
    """
    Return the Apprise form of a Discord webhook, applying UI options.

    ``https://discord.com/api/webhooks/{id}/{token}`` becomes
    ``discord://{id}/{token}``. ``None`` means "leave it alone", an empty
    string removes the value. Non-Discord URLs are returned unchanged.
    """
    parsed = _parse_discord_target(url)
    if parsed is None:
        return url
    webhook_id, token, existing_bot, param_list = parsed
    params: dict[str, str] = dict(param_list)

    name = existing_bot if botname is None else botname.strip()
    if avatar_url is not None:
        if avatar_url.strip():
            params["avatar_url"] = avatar_url.strip()
        else:
            params.pop("avatar_url", None)
    if embed is not None:
        params["format"] = "markdown" if embed else "text"
    if footer is not None:
        params["footer"] = "yes" if footer else "no"
    if fields is not None:
        params["fields"] = "yes" if fields else "no"

    netloc = webhook_id
    if name:
        netloc = f"{urllib.parse.quote(name, safe='')}@{webhook_id}"
    path = f"/{urllib.parse.quote(token, safe='')}"
    return urllib.parse.urlunsplit(
        ("discord", netloc, path, urllib.parse.urlencode(params), "")
    )


def discord_url_settings(url: str) -> dict[str, Any] | None:
    """
    Read the editable settings back out of a Discord target.

    Returns ``None`` for non-Discord URLs so the UI can leave the Discord
    controls untouched while editing other services.
    """
    parsed = _parse_discord_target(url)
    if parsed is None:
        return None
    _webhook_id, _token, botname, param_list = parsed
    params = dict(param_list)
    return {
        "botname": botname,
        "avatar_url": params.get("avatar_url", ""),
        "embed": params.get("format", "").strip().lower() == "markdown",
        "footer": _discord_bool(params, "footer", False),
        "fields": _discord_bool(params, "fields", True),
    }


def validate_urls(urls: Iterable[str] | str) -> tuple[list[str], list[str]]:
    """
    Split *urls* into the ones Apprise accepts and the ones it rejects.

    Returns ``(valid, invalid)``. Without Apprise installed nothing can be
    validated, so every entry is reported as valid and delivery will later
    fail with an explanatory message.
    """
    cleaned = _clean_urls(urls)
    if not cleaned:
        return [], []
    apprise = _apprise_module()
    if apprise is None:
        return cleaned, []
    valid: list[str] = []
    invalid: list[str] = []
    for url in cleaned:
        try:
            added = apprise.Apprise().add(url)
        except Exception:
            added = False
        (valid if added else invalid).append(url)
    return valid, invalid


def _start_daemon(target, *, args: tuple = (), name: str) -> None:
    """Run *target* on a daemon thread (separate function so tests can stub it)."""
    threading.Thread(target=target, args=args, name=name, daemon=True).start()


class NotificationDispatcher:
    """Fan a single event out to every configured Apprise target."""

    def __init__(self) -> None:
        self._settings: Any = None

    def bind(self, settings: Any) -> None:
        """Attach the settings object whose values drive delivery."""
        self._settings = settings

    # -- settings access -----------------------------------------------

    def _get(self, name: str, default: Any = None) -> Any:
        if self._settings is None:
            return default
        value = getattr(self._settings, name, default)
        return default if value is None else value

    def urls(self) -> list[str]:
        """Every configured Apprise URL, trimmed and without blanks."""
        return _clean_urls(self._get("apprise_urls", []))

    def name(self) -> str:
        """Optional name prefixed to outgoing titles.

        A pasted Apprise URL is rejected here as well as in the settings UI:
        the title is sent to every target, so a webhook token in it would be
        leaked to all of them.
        """
        name = str(self._get("notification_name", "") or "").strip()
        if "://" in name:
            logger.warning(
                "Ignoring notification_name that looks like a URL; "
                "it would leak credentials in every notification title."
            )
            return ""
        return name

    def configured(self) -> bool:
        return bool(self.urls())

    def enabled_for(self, event: str) -> bool:
        return bool(self._get(f"notify_{event}", True))

    # -- delivery ------------------------------------------------------

    def send(
        self, event: str, title: str, body: str, *, block: bool = False
    ) -> bool:
        """
        Queue *title*/*body* for *event* and return whether it was dispatched.

        Runs on a daemon thread by default. ``block=True`` delivers inline,
        which the shutdown path uses because a daemon thread would be killed
        with the process before it could finish.
        """
        if not self.enabled_for(event) or not self.configured():
            return False
        title = self._titled(title)
        if block:
            self._deliver_and_log(title, body)
        else:
            _start_daemon(
                self._deliver_and_log,
                args=(title, body),
                name="tdm-notification",
            )
        return True

    def _titled(self, title: str) -> str:
        name = self.name()
        return f"[{name}] {title}" if name else title

    def _deliver_and_log(self, title: str, body: str) -> bool:
        ok, detail = self.deliver(title, body)
        if not ok:
            logger.warning("Notification delivery failed: %s", detail)
        return ok

    def deliver(
        self,
        title: str,
        body: str,
    ) -> tuple[bool, str]:
        """
        Send one message synchronously and report (ok, detail).

        Every URL is attempted independently; Apprise itself keeps going when
        one target rejects the message.
        """
        targets = self.urls()
        if not targets:
            return False, "No Apprise URLs are configured."
        apprise = _apprise_module()
        if apprise is None:
            return (
                False,
                "The Apprise package is not installed; rebuild with "
                "requirements-nicegui.txt.",
            )
        # Apprise has no URL argument for the embed accent; patch it before
        # the targets are added so every Discord message uses the same colour.
        apply_embed_color(DISCORD_EMBED_COLOR)
        try:
            client = apprise.Apprise()
        except Exception as exc:  # a bad plugin must not reach the caller
            return False, f"{type(exc).__name__}: {exc}"
        added = 0
        for url in targets:
            try:
                if client.add(url):
                    added += 1
                    continue
            except Exception:
                pass
            logger.warning("Ignoring invalid Apprise URL: %s", redact_url(url))
        if not added:
            return False, "None of the configured Apprise URLs are valid."
        try:
            delivered = client.notify(body=body, title=title)
        except Exception as exc:  # a transport must never reach the caller
            return False, f"{type(exc).__name__}: {exc}"
        if delivered:
            return True, f"Delivered to {added} target(s)."
        return False, "Apprise could not deliver to any target."

    def test(self) -> tuple[bool, str]:
        """Send a probe message and report the outcome verbatim."""
        if not self.configured():
            return False, "Add at least one Apprise URL first."
        return self.deliver(
            self._titled("Test notification"),
            "If you can read this, Apprise delivery works.",
        )


notifications = NotificationDispatcher()
