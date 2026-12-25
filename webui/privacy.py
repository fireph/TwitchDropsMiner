"""Helpers for values the UI should not show in full by default."""

from __future__ import annotations

#: Allowed values for the ``user_id_display`` setting.
USER_ID_DISPLAYS = ("full", "partial", "hidden")

_MASK = "\u2022"
_HIDDEN_LENGTH = 8


def display_user_id(user_id: int | None, mode: str = "full") -> str:
    """Format a Twitch user id according to the privacy setting.

    ``partial`` keeps the first and last third so the account stays
    recognisable without exposing the whole id; ``hidden`` always renders the
    same number of dots so the id length does not leak either. Unknown mode
    values fall back to ``full``.
    """
    if user_id is None:
        return "-"
    raw = str(user_id)
    if mode == "hidden":
        return _MASK * _HIDDEN_LENGTH
    if mode == "partial":
        if len(raw) <= 2:
            return _MASK * _HIDDEN_LENGTH
        keep = max(1, len(raw) // 3)
        return raw[:keep] + _MASK * (len(raw) - 2 * keep) + raw[-keep:]
    return raw


def is_valid_user_id_display(mode: object) -> bool:
    return mode in USER_ID_DISPLAYS
