"""
Notification settings for the WebUI.

Everything is configured with Apprise URLs, one per line. That keeps the UI
transport-agnostic: Discord, Telegram, ntfy, Gotify, Matrix, mail and the rest
all arrive as URLs rather than as fields this project has to know about.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from nicegui import ui

from translate import _
from webui.notifications import (
    EVENT_KEYS,
    apprise_available,
    notifications,
    redact_url,
    validate_urls,
)

if TYPE_CHECKING:
    from webui.manager import WebUIManager

_PLACEHOLDER = "\n".join(
    (
        "discord://webhook_id/webhook_token",
        "tgram://bot_token/chat_id",
        "ntfy://topic",
        "gotify://host/token",
    )
)


class NotificationSection:
    """Card holding the Apprise targets, the optional name, and event toggles."""

    def __init__(self, manager: "WebUIManager") -> None:
        self._manager = manager
        # Per-browser-client widget refs, keyed by client id, so one tab's
        # edits refresh that tab's status line only.
        self._el: dict[str, dict[str, object]] = {}

    @property
    def _settings(self):
        return self._manager._twitch.settings

    def build(self) -> None:
        settings = self._settings
        client = ui.context.client
        widgets: dict[str, object] = {}
        self._el[client.id] = widgets

        with (
            ui.card()
            .props("flat bordered")
            .classes("q-pa-sm flex flex-col w-full")
        ):
            ui.label(_("webui", "settings", "notifications", "title")).classes(
                "font-bold text-sm"
            )
            ui.label(_("webui", "settings", "notifications", "hint")).classes(
                "text-xs text-grey-500 whitespace-pre-wrap"
            )
            ui.link(
                _("webui", "settings", "notifications", "docs"),
                "https://github.com/caronc/apprise/wiki",
                new_tab=True,
            ).classes("text-xs")

            ui.textarea(
                label=_("webui", "settings", "notifications", "urls"),
                value="\n".join(str(url) for url in self._urls()),
                placeholder=_PLACEHOLDER,
                on_change=lambda e: self._on_urls(e.value, e.sender.client),
            ).classes("w-full text-sm").props("dense outlined autogrow")

            widgets["status"] = ui.label("").classes(
                "text-xs text-grey-500 whitespace-pre-wrap"
            )

            ui.label(_("webui", "settings", "notifications", "name")).classes(
                "text-sm mt-1"
            )
            ui.input(
                value=str(getattr(settings, "notification_name", "") or ""),
                placeholder="TDM",
                on_change=lambda e: self._on_name(e.value),
            ).classes("w-full text-sm").props("dense")

            ui.label(_("webui", "settings", "notifications", "events")).classes(
                "text-sm font-bold mt-1"
            )
            for key in EVENT_KEYS:
                with ui.row().classes("items-center gap-2 text-sm w-full"):
                    ui.label(
                        _("webui", "settings", "notifications", f"event_{key}")
                    ).classes("flex-1")
                    ui.switch(
                        value=bool(getattr(settings, f"notify_{key}", True)),
                        on_change=lambda e, k=key: self._on_event(k, e.value),
                    )

            ui.button(
                _("webui", "settings", "notifications", "test"),
                on_click=self._on_test,
            ).props("no-caps").classes("text-sm q-px-md mt-1")

        self._refresh_status(client)
        if hasattr(client, "on_disconnect"):
            client.on_disconnect(lambda cid=client.id: self._el.pop(cid, None))

    # ------------------------------------------------------------------
    # Persistence
    # ------------------------------------------------------------------

    def _urls(self) -> list[str]:
        raw = getattr(self._settings, "apprise_urls", []) or []
        if isinstance(raw, str):
            raw = raw.splitlines()
        return [str(url).strip() for url in raw if str(url).strip()]

    def _on_urls(self, value: str, client) -> None:
        self._save(
            "apprise_urls",
            [line.strip() for line in (value or "").splitlines() if line.strip()],
        )
        self._refresh_status(client)

    def _on_name(self, value: str) -> None:
        self._save("notification_name", (value or "").strip()[:64])

    def _on_event(self, key: str, value: bool) -> None:
        self._save(f"notify_{key}", bool(value))

    def _save(self, name: str, value: object) -> None:
        setattr(self._settings, name, value)
        self._settings.save(force=True)

    # ------------------------------------------------------------------
    # Status line and test delivery
    # ------------------------------------------------------------------

    def _refresh_status(self, client) -> None:
        """Re-render one browser's validation summary from the saved settings."""
        widgets = self._el.get(getattr(client, "id", None), None)
        if not widgets or "status" not in widgets:
            return
        urls = self._urls()
        if not apprise_available():
            text = _("webui", "settings", "notifications", "apprise_missing")
        elif not urls:
            text = _("webui", "settings", "notifications", "status_empty")
        else:
            valid, invalid = validate_urls(urls)
            if invalid:
                shown = ", ".join(redact_url(url) for url in invalid)
                text = _("webui", "settings", "notifications", "status_invalid").format(
                    urls=shown
                )
            else:
                text = _(
                    "webui", "settings", "notifications", "status_configured"
                ).format(count=len(valid))
        widgets["status"].set_text(text)  # type: ignore[attr-defined]

    async def _on_test(self) -> None:
        ok, detail = await asyncio.to_thread(notifications.test)
        ui.notify(
            detail,
            type="positive" if ok else "negative",
            position="top",
            timeout=6000,
        )
