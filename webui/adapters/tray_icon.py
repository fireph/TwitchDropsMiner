from __future__ import annotations

from typing import TYPE_CHECKING

from nicegui import app, ui

from webui.html_utils import favicon_js, notification_js
from webui.notifications import notifications

if TYPE_CHECKING:
    from webui.manager import WebUIManager


class TrayIconAdapter:
    """Mirrors TrayIcon - no-op for web UI"""

    def __init__(self, manager: "WebUIManager"):
        self._manager = manager

    def change_icon(self, icon_name: str):
        self._manager._current_icon = icon_name
        for client in app.clients():
            with client:
                ui.run_javascript(favicon_js(icon_name))

    def update_title(self, drop):
        pass

    def restore(self):
        pass

    def stop(self):
        pass

    def notify(self, message: str, title: str | None = None, duration: float = 10):
        # Outbound delivery is independent of the browser preference: a
        # headless container has no browser open, which is exactly where these
        # matter. The miner only reaches this path when a drop is claimed.
        thumbnail = ""
        drop = self._current_claim_drop()
        for benefit in getattr(drop, "benefits", None) or ():
            url = getattr(benefit, "image_url", "")
            if url:
                thumbnail = str(url)
                break
        notifications.send(
            "drop_claimed",
            title or "Twitch Drops Miner",
            message,
            thumbnail_url=thumbnail,
        )
        if not self._manager._twitch.settings.tray_notifications:
            return
        text = f"{title}: {message}" if title else message
        js = notification_js(title or "Twitch Drops Miner", message)

        for client in app.clients():
            with client:
                ui.notify(text, timeout=duration * 1000)
                ui.run_javascript(js)

    def _current_claim_drop(self):
        # Imported lazily: webui.patches loads this module's siblings during
        # startup, and only the claim path needs the drop object.
        try:
            from webui.patches import current_drop
        except Exception:
            return None
        return current_drop.get()
