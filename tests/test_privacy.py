"""Tests for the privacy display helpers."""

from __future__ import annotations

import pytest

from webui.privacy import (
    USER_ID_DISPLAYS,
    display_user_id,
    is_valid_user_id_display,
)


def test_user_id_full_is_unchanged() -> None:
    assert display_user_id(713484220, "full") == "713484220"


def test_user_id_partial_keeps_ends() -> None:
    assert display_user_id(713484220, "partial") == "713\u2022\u2022\u2022220"


def test_user_id_hidden_does_not_leak_length() -> None:
    assert display_user_id(713484220, "hidden") == "\u2022" * 8
    assert display_user_id(1, "hidden") == "\u2022" * 8


def test_user_id_partial_short_ids_are_hidden() -> None:
    assert display_user_id(42, "partial") == "\u2022" * 8


def test_user_id_missing_user_is_a_dash() -> None:
    assert display_user_id(None, "full") == "-"
    assert display_user_id(None, "hidden") == "-"


def test_unknown_mode_falls_back_to_full() -> None:
    assert display_user_id(713484220, "typo") == "713484220"


@pytest.mark.parametrize("mode", USER_ID_DISPLAYS)
def test_known_modes_are_valid(mode: str) -> None:
    assert is_valid_user_id_display(mode)


def test_unknown_mode_is_invalid() -> None:
    assert not is_valid_user_id_display("everything")
    assert not is_valid_user_id_display(None)
