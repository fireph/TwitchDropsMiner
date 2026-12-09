"""
Notification settings for the WebUI.

Everything is configured with Apprise URLs, one per line. That keeps the UI
transport-agnostic: Discord, Telegram, ntfy, Gotify, Matrix, mail and the rest
all arrive as URLs rather than as fields this project has to know about.

Discord gets a small convenience layer: a normal
``https://discord.com/api/webhooks/...`` link is converted to the Apprise
``discord://`` form, and optional controls add the embed, bot name and avatar
parameters. Other services are stored verbatim.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

from nicegui import ui

from translate import _
from webui.notifications import (
    DISCORD_DEFAULT_AVATAR_URL,
    DISCORD_DEFAULT_BOT_NAME,
    EVENT_KEYS,
    apprise_available,
    discord_url_settings,
    is_discord_target,
    normalize_discord_url,
    notifications,
    redact_url,
    validate_urls,
)

if TYPE_CHECKING:
    from webui.manager import WebUIManager

_PLACEHOLDER = "https://discord.com/api/webhooks/... or discord://..."


class NotificationSection:
    """Card holding the Apprise targets, Discord options and event toggles."""

    def __init__(self, manager: "WebUIManager") -> None:
        self._manager = manager
        # Per-browser-client widget refs, keyed by client id, so one tab's
        # edits refresh that tab's status line only.
        self._el: dict[str, dict[str, object]] = {}

    @property
    def _settings(self):
        return self._manager._twitch.settings

    # ------------------------------------------------------------------
    # Widget helpers
    # ------------------------------------------------------------------

    def _widgets(self, client) -> dict[str, object]:
        return self._el.get(getattr(client, "id", None), {})

    @staticmethod
    def _value(widgets: dict[str, object], key: str, default: Any = "") -> Any:
        element = widgets.get(key)
        return getattr(element, "value", default)

    @staticmethod
    def _set_value(widgets: dict[str, object], key: str, value: Any) -> None:
        element = widgets.get(key)
        if element is not None:
            element.value = value  # type: ignore[attr-defined]

    def _build_draft_url(self, widgets: dict[str, object], raw: str) -> str:
        """Turn *raw* into the Apprise URL the Add/Save button would store."""
        raw = (raw or "").strip()
        if not raw or not is_discord_target(raw):
            return raw
        return normalize_discord_url(
            raw,
            botname=str(self._value(widgets, "bot") or ""),
            avatar_url=str(self._value(widgets, "avatar") or ""),
            embed=bool(self._value(widgets, "embed", True)),
            # No footer control: Discord embeds are kept clean.
            footer=False,
            fields=bool(self._value(widgets, "fields", True)),
        )

    # ------------------------------------------------------------------
    # Layout
    # ------------------------------------------------------------------

    def build(self) -> None:
        settings = self._settings
        client = ui.context.client
        widgets: dict[str, object] = {"editing": None}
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
                add_button = ui.button(
                    _("webui", "settings", "notifications", "add"),
                    on_click=lambda c=client: self._on_add(c),
                ).props("dense no-caps")
                cancel_button = ui.button(
                    icon="close",
                    on_click=lambda c=client: self._on_cancel(c),
                ).props("dense flat round")
                cancel_button.set_visibility(False)
                new_url.on(
                    "keydown.enter",
                    lambda _=None, c=client: self._on_add(c),
                )
            widgets["url"] = new_url
            widgets["add"] = add_button
            widgets["cancel"] = cancel_button

            with ui.expansion(
                _("webui", "settings", "notifications", "discord_options"),
                icon="smart_toy",
                value=True,
            ).classes("w-full text-xs"):
                ui.label(
                    _("webui", "settings", "notifications", "discord_hint")
                ).classes("text-xs text-grey-500 whitespace-pre-wrap")
                bot_input = (
                    ui.input(
                        label=_("webui", "settings", "notifications", "bot_name"),
                        value=DISCORD_DEFAULT_BOT_NAME,
                    )
                    .classes("w-full text-xs")
                    .props("dense outlined")
                )
                avatar_input = (
                    ui.input(
                        label=_("webui", "settings", "notifications", "avatar_url"),
                        value=DISCORD_DEFAULT_AVATAR_URL,
                    )
                    .classes("w-full text-xs")
                    .props("dense outlined")
                )
                with ui.row().classes("items-center gap-4"):
                    embed_switch = ui.switch(
                        _("webui", "settings", "notifications", "embed"),
                        value=True,
                    ).classes("text-xs")
                    fields_switch = ui.switch(
                        _("webui", "settings", "notifications", "fields"),
                        value=True,
                    ).classes("text-xs")
                ui.label(
                    _("webui", "settings", "notifications", "fields_hint")
                ).classes("text-xs text-grey-500")
                widgets["bot"] = bot_input
                widgets["avatar"] = avatar_input
                widgets["embed"] = embed_switch
                widgets["fields"] = fields_switch

            widgets["list"] = ui.column().classes("w-full gap-1")
            widgets["status"] = ui.label("").classes(
                "text-xs text-grey-500 whitespace-pre-wrap"
            )
            ui.button(
                _("webui", "settings", "notifications", "test"),
                on_click=self._on_test,
            ).props("no-caps").classes("text-sm")

            ui.label(_("webui", "settings", "notifications", "name")).classes(
                "text-sm mt-1"
            )
            name_input = (
                ui.input(
                    value=str(getattr(settings, "notification_name", "") or ""),
                    placeholder="TDM",
                    on_change=lambda e, c=client: self._on_name(e.value, c),
                )
                .classes("w-full text-sm")
                .props("dense")
            )
            widgets["name"] = name_input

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

    def _set_editing(self, widgets: dict[str, object], editing: bool) -> None:
        add_button = widgets.get("add")
        cancel_button = widgets.get("cancel")
        if add_button is not None:
            add_button.set_text(  # type: ignore[attr-defined]
                _("webui", "settings", "notifications", "save")
                if editing
                else _("webui", "settings", "notifications", "add")
            )
        if cancel_button is not None:
            cancel_button.set_visibility(editing)  # type: ignore[attr-defined]

    def _on_add(self, client) -> None:
        """Add the draft target, or save it over the one being edited."""
        widgets = self._widgets(client)
        field = widgets.get("url")
        raw = str(getattr(field, "value", "") or "").strip()
        if not raw:
            return
        url = self._build_draft_url(widgets, raw)
        urls = self._urls()
        editing = widgets.get("editing")
        if isinstance(editing, int) and 0 <= editing < len(urls):
            urls[editing] = url
            widgets["editing"] = None
        else:
            if url in urls:
                ui.notify(
                    _("webui", "settings", "notifications", "already_configured"),
                    type="warning",
                    position="top",
                )
                return
            urls.append(url)
        self._save("apprise_urls", urls)
        if field is not None:
            field.value = ""  # type: ignore[attr-defined]
        self._set_editing(widgets, False)
        self._render(client)

    def _on_edit(self, index: int, client) -> None:
        urls = self._urls()
        if not (0 <= index < len(urls)):
            return
        url = urls[index]
        widgets = self._widgets(client)
        self._set_value(widgets, "url", url)
        options = discord_url_settings(url)
        if options is not None:
            self._set_value(widgets, "bot", options["botname"])
            self._set_value(widgets, "avatar", options["avatar_url"])
            self._set_value(widgets, "embed", options["embed"])
            self._set_value(widgets, "fields", options["fields"])
        widgets["editing"] = index
        self._set_editing(widgets, True)

    def _on_cancel(self, client) -> None:
        widgets = self._widgets(client)
        widgets["editing"] = None
        self._set_value(widgets, "url", "")
        self._set_editing(widgets, False)

    def _on_remove(self, index: int, client) -> None:
        urls = self._urls()
        if not (0 <= index < len(urls)):
            return
        del urls[index]
        self._save("apprise_urls", urls)
        self._on_cancel(client)
        self._render(client)

    def _on_name(self, value: str, client) -> None:
        name = (value or "").strip()
        if "://" in name:
            # A pasted Apprise URL belongs in the target list, never in the
            # title: the title goes to every target, so its token would leak.
            widgets = self._widgets(client)
            field = widgets.get("name")
            if field is not None:
                current = str(
                    getattr(self._settings, "notification_name", "") or ""
                )
                # Reset on the next tick; assigning inside the change handler
                # is overwritten by the input's own model update.
                ui.timer(0.05, lambda: field.set_value(current), once=True)
            ui.notify(
                _("webui", "settings", "notifications", "name_is_url"),
                type="warning",
                position="top",
            )
            return
        self._save("notification_name", name[:64])

    def _on_event(self, key: str, value: bool) -> None:
        self._save(f"notify_{key}", bool(value))

    def _save(self, name: str, value: object) -> None:
        setattr(self._settings, name, value)
        self._settings.save(force=True)

    # ------------------------------------------------------------------
    # Status line and delivery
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
                            icon="edit",
                            on_click=lambda _, i=index: self._on_edit(i, client),
                        ).props("flat dense round size=sm").tooltip(
                            _("webui", "settings", "notifications", "edit")
                        )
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
