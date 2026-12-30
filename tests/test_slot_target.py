"""When a slot is still the one a dialog showed."""
from __future__ import annotations

from dataclasses import replace

import pytest

from .conftest import load_component_module

slot_target = load_component_module("slot_target")

IEEE = "00:0d:6f:00:11:22:33:44"


def _target(name="Kari", pin="unknown", revision=0):
    seen = {"name": name, "pin": pin, "has_pin": pin in ("set", "used")}
    return slot_target.SlotTarget(IEEE, 5, revision, seen)


def test_an_untouched_slot_is_equal_and_has_the_same_user():
    assert _target() == _target()
    assert _target().same_user(_target())


def test_an_unlock_is_no_change_of_user_but_not_equal():
    assert _target() != _target(pin="used")
    assert _target().same_user(_target(pin="used"))


@pytest.mark.parametrize(
    "now",
    [
        _target(revision=1),
        _target(name="Ola"),
        _target(pin="set"),
        _target(pin="used", revision=1),
        replace(_target(), slot=6),
        replace(_target(), ieee="00:0d:6f:00:11:22:33:55"),
    ],
)
def test_anything_else_may_be_another_user(now):
    assert _target() != now
    assert not _target().same_user(now)


def test_an_address_is_the_same_in_either_case():
    assert slot_target.same_address(IEEE, IEEE.upper())
    assert not slot_target.same_address(IEEE, IEEE[:-1] + "5")
