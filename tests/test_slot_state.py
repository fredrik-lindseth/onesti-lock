"""The stored slot: its shape, what older releases left behind, and the transitions."""
from __future__ import annotations

import pytest

from .conftest import load_component_module

slot_state = load_component_module("slot_state")
const = load_component_module("const")

STATES = ("unknown", "set", "used", "cleared")


def _slot(name, pin):
    return {"name": name, "pin": pin, "has_pin": pin in ("set", "used")}


def test_the_states_are_these_four():
    assert const.PIN_STATES == STATES


def test_a_built_slot_has_the_stored_schema():
    assert slot_state.normalize({}) == const.DEFAULT_SLOT


class TestNormalize:
    @pytest.mark.parametrize("pin", STATES)
    def test_a_slot_in_the_current_shape_is_kept(self, pin):
        assert slot_state.normalize(_slot("Kari", pin)) == _slot("Kari", pin)

    @pytest.mark.parametrize("pin", STATES)
    @pytest.mark.parametrize("stored", [{}, {"has_pin": None}])
    def test_pin_stands_alone_without_has_pin(self, pin, stored):
        assert slot_state.normalize({"name": "Kari", "pin": pin, **stored}) == _slot("Kari", pin)

    @pytest.mark.parametrize(
        ("pin", "has_pin", "after"),
        [
            ("unknown", True, "set"),
            ("cleared", True, "set"),
            ("set", False, "unknown"),
            ("used", False, "unknown"),
        ],
    )
    def test_has_pin_wins_where_the_two_disagree(self, pin, has_pin, after):
        """1.3.0 and older keep a `pin` they do not know and change only has_pin."""
        stored = {"name": "Kari", "pin": pin, "has_pin": has_pin}
        assert slot_state.normalize(stored) == _slot("Kari", after)

    @pytest.mark.parametrize(("has_pin", "pin"), [(True, "set"), (False, "unknown")])
    def test_a_slot_from_1_6_0_has_only_has_pin(self, has_pin, pin):
        assert slot_state.normalize({"name": "Kari", "has_pin": has_pin}) == _slot("Kari", pin)

    @pytest.mark.parametrize("junk", ["", "SET", "1234", None, True, 1])
    def test_a_state_we_do_not_have_is_derived_instead(self, junk):
        """So `pin` is always a word from the list, never a code put there by hand."""
        stored = {"name": "Kari", "pin": junk, "has_pin": True}
        assert slot_state.normalize(stored) == _slot("Kari", "set")

    def test_other_fields_are_dropped(self):
        stored = {"name": "Kari", "has_pin": True, "has_rfid": True, "junk": 1}
        assert slot_state.normalize(stored) == _slot("Kari", "set")


class TestLoadSlots:
    def test_blank_slots_are_dropped(self):
        stored = {
            "3": {"name": "", "has_pin": False},
            "4": {"name": "", "pin": "cleared", "has_pin": False},
            "5": {"name": "Kari", "has_pin": False},
            "6": {"name": "", "has_pin": True},
            "7": {},
        }
        assert slot_state.load_slots(stored) == {"5": _slot("Kari", "unknown"), "6": _slot("", "set")}

    def test_loading_twice_changes_nothing(self):
        once = slot_state.load_slots({str(i): _slot("Kari", pin) for i, pin in enumerate(STATES)})
        assert slot_state.load_slots(once) == once

    def test_the_stored_slots_are_not_touched(self):
        stored = {"5": {"name": "Kari", "has_pin": True}}
        slot_state.load_slots(stored)["5"]["name"] = "Ola"
        assert stored == {"5": {"name": "Kari", "has_pin": True}}


@pytest.mark.parametrize("pin", STATES)
def test_known_is_a_name_or_a_pin(pin):
    assert slot_state.is_known(_slot("Kari", pin))
    assert slot_state.is_known(_slot("", pin)) is (pin in ("set", "used"))


class TestTransitions:
    @pytest.mark.parametrize("pin", STATES)
    def test_a_name_says_nothing_about_the_pin(self, pin):
        assert slot_state.with_name(_slot("Kari", pin), "Ola") == _slot("Ola", pin)
        assert slot_state.with_name(_slot("Kari", pin), "") == _slot("", pin)

    def test_naming_a_slot_with_nothing_stored(self):
        assert slot_state.with_name(None, "Kari") == _slot("Kari", "unknown")

    def test_setting_a_pin(self):
        assert slot_state.with_pin_set("Kari") == _slot("Kari", "set")
        assert slot_state.with_pin_set("") == _slot("", "set")

    @pytest.mark.parametrize("pin", STATES)
    def test_clearing_keeps_the_name(self, pin):
        assert slot_state.with_pin_cleared(_slot("Kari", pin)) == _slot("Kari", "cleared")

    def test_clearing_an_unnamed_slot_leaves_nothing_known(self):
        assert not slot_state.is_known(slot_state.with_pin_cleared(_slot("", "set")))
        assert not slot_state.is_known(slot_state.with_pin_cleared(None))

    @pytest.mark.parametrize(
        ("before", "after"),
        [("unknown", "used"), ("cleared", "used"), ("set", "set"), ("used", "used")],
    )
    def test_a_used_code(self, before, after):
        assert slot_state.with_pin_used(_slot("Kari", before)) == _slot("Kari", after)

    def test_a_used_code_on_a_slot_with_nothing_stored(self):
        assert slot_state.with_pin_used(None) == _slot("", "used")

    @pytest.mark.parametrize(
        ("before", "after"),
        [("unknown", "unknown"), ("cleared", "unknown"), ("set", "set"), ("used", "used")],
    )
    def test_a_pin_the_lock_never_confirmed(self, before, after):
        assert slot_state.with_pin_unconfirmed(_slot("Kari", before)) == _slot("Kari", after)

    def test_an_unconfirmed_pin_on_a_slot_with_nothing_stored(self):
        assert not slot_state.is_known(slot_state.with_pin_unconfirmed(None))

    def test_the_slot_passed_in_is_not_touched(self):
        before = _slot("Kari", "unknown")
        slot_state.with_name(before, "Ola")
        slot_state.with_pin_cleared(before)
        slot_state.with_pin_used(before)
        assert before == _slot("Kari", "unknown")
