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

_PLACEHOLDER = "discord://webhook_id/webhook_token"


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
                "https://appriseit.com/services/?f=popular",
                new_tab=True,
            ).classes("text-xs")

            ui.label(_("webui", "settings", "notifications", "urls")).classes(
                "text-sm mt-1"
            )
            with ui.row().classes("w-full items-center gap-1 no-wrap"):
                new_url = (
                    ui.input(placeholder=_PLACEHOLDER)
                    .classes("flex-1 text-xs")
                    .props("dense outlined")
                )
                ui.button(
                    icon="add",
                    on_click=lambda: self._on_add(new_url, client),
                ).props("dense flat round").tooltip(
                    _("webui", "settings", "notifications", "add")
                )
                new_url.on(
                    "keydown.enter",
                    lambda _=None: self._on_add(new_url, client),
                )

            widgets["list"] = ui.column().classes("w-full gap-1")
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

        self._render(client)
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

    def _on_add(self, field, client) -> None:
        """Append whatever is in the input, ignoring blanks and duplicates."""
        url = (field.value or "").strip()
        if not url:
            return
        urls = self._urls()
        if url in urls:
            field.value = ""
            return
        urls.append(url)
        self._save("apprise_urls", urls)
        field.value = ""
        self._render(client)

    def _on_remove(self, index: int, client) -> None:
        urls = self._urls()
        if not (0 <= index < len(urls)):
            return
        del urls[index]
        self._save("apprise_urls", urls)
        self._render(client)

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

    def _render(self, client) -> None:
        """Redraw one browser's target list and validation summary."""
        widgets = self._el.get(getattr(client, "id", None), None)
        if not widgets:
            return
        urls = self._urls()
        valid, invalid = validate_urls(urls) if urls else ([], [])
        invalid_set = set(invalid)

        container = widgets.get("list")
        if container is not None:
            container.clear()
            with container:
                for index, url in enumerate(urls):
                    with ui.row().classes(
                        "w-full items-center gap-1 no-wrap text-xs"
                    ):
                        ui.label(redact_url(url)).classes(
                            "flex-1 truncate "
                            + ("text-red-400" if url in invalid_set else "")
                        ).tooltip(url)
                        ui.button(
                            icon="close",
                            on_click=lambda _, i=index: self._on_remove(i, client),
                        ).props("flat dense round size=sm").tooltip(
                            _("webui", "settings", "notifications", "remove")
                        )

        if not apprise_available():
            text = _("webui", "settings", "notifications", "apprise_missing")
        elif not urls:
            text = _("webui", "settings", "notifications", "status_empty")
        elif invalid:
            shown = ", ".join(redact_url(url) for url in invalid)
            text = _("webui", "settings", "notifications", "status_invalid").format(
                urls=shown
            )
        else:
            text = _("webui", "settings", "notifications", "status_configured").format(
                count=len(valid)
            )
        widgets["status"].set_text(text)  # type: ignore[attr-defined]

    async def _on_test(self) -> None:
        ok, detail = await asyncio.to_thread(notifications.test)
        ui.notify(
            detail,
            type="positive" if ok else "negative",
            position="top",
            timeout=6000,
        )
