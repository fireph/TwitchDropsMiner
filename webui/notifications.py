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
        """Optional name prefixed to outgoing titles."""
        return str(self._get("notification_name", "") or "").strip()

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

    def deliver(self, title: str, body: str) -> tuple[bool, str]:
        """
        Send one message synchronously and report (ok, detail).

        Every URL is attempted independently; Apprise itself keeps going when
        one target rejects the message.
        """
        urls = self.urls()
        if not urls:
            return False, "No Apprise URLs are configured."
        apprise = _apprise_module()
        if apprise is None:
            return (
                False,
                "The Apprise package is not installed; rebuild with "
                "requirements-nicegui.txt.",
            )
        try:
            client = apprise.Apprise()
        except Exception as exc:  # a bad plugin must not reach the caller
            return False, f"{type(exc).__name__}: {exc}"
        added = 0
        for url in urls:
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
