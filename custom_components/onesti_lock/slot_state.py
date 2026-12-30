"""What Home Assistant knows about a slot, and how that changes.

Pure logic with no Home Assistant import. The coordinator and the 2.4
migration both read stored slots through load_slots(), so a save from an older
release means the same whichever of them meets it first.

`pin` holds one of the four PIN_* states in const.py. `has_pin` mirrors it and
is written for releases up to 1.6.0, which read and write nothing else. They
leave the entry version alone, so no migration step runs on the way back up
and the state is worked out on every load. 1.4.0 to 1.6.0 drop `pin` on their
first save. 1.3.0 and older keep it as it was and change only `has_pin`, so
where the two disagree, `has_pin` is the newer.
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal, TypedDict

from .const import PIN_CLEARED, PIN_SET, PIN_STATES, PIN_UNKNOWN, PIN_USED

# The values of PIN_STATES.
type PinStatus = Literal["unknown", "set", "used", "cleared"]


class SlotData(TypedDict):
    """A slot as it is stored. DEFAULT_SLOT in const.py is the empty one."""

    name: str
    pin: PinStatus
    has_pin: bool


def _has_pin(pin: PinStatus) -> bool:
    return pin in (PIN_SET, PIN_USED)


def _record(name: str, pin: PinStatus) -> SlotData:
    """The one place a slot is built, so has_pin cannot disagree with pin."""
    return {"name": name, "pin": pin, "has_pin": _has_pin(pin)}


# DEFAULT_SLOT in const.py; tests/test_slot_state.py holds the two equal.
_EMPTY = _record("", PIN_UNKNOWN)


def is_known(slot: SlotData) -> bool:
    """Whether there is anything to show, and so to store, for this slot."""
    return bool(slot["name"] or slot["has_pin"])


def normalize(stored: Mapping[str, Any]) -> SlotData:
    """A stored slot in the current shape, whichever release wrote it.

    has_pin decides when `pin` is missing or says otherwise. An old has_pin of
    False meant never set from here, cleared from here or not known, with
    nothing to tell them apart, so it becomes unknown.
    """
    pin: Any = stored.get("pin")
    has_pin = stored.get("has_pin")
    if pin not in PIN_STATES or (has_pin is not None and has_pin != _has_pin(pin)):
        pin = PIN_SET if has_pin else PIN_UNKNOWN
    return _record(stored.get("name", ""), pin)


def load_slots(stored: Mapping[str, Mapping[str, Any]]) -> dict[str, SlotData]:
    """Every stored slot in the current shape, without the blank ones."""
    slots = {key: normalize(slot) for key, slot in stored.items()}
    return {key: slot for key, slot in slots.items() if is_known(slot)}


# The transitions. Each takes the slot as it is, or None when nothing is
# stored, and returns the new one. The caller drops a result that is not known.


def with_name(slot: SlotData | None, name: str) -> SlotData:
    """Named, or with an empty name unnamed. Says nothing about the PIN."""
    return _record(name, (slot or _EMPTY)["pin"])


def with_pin_set(name: str) -> SlotData:
    """The lock took a PIN from Home Assistant, whatever the slot held before."""
    return _record(name, PIN_SET)


def with_pin_unconfirmed(slot: SlotData | None) -> SlotData:
    """A Set PIN went out and the lock never answered.

    It may have taken the code, so a slot cleared from here is no longer known
    to be without one. A slot that had a code still has one, old or new.
    """
    slot = slot or _EMPTY
    return _record(slot["name"], PIN_UNKNOWN if slot["pin"] == PIN_CLEARED else slot["pin"])


def with_pin_cleared(slot: SlotData | None) -> SlotData:
    """The lock took a clear from Home Assistant. The name stays."""
    return _record((slot or _EMPTY)["name"], PIN_CLEARED)


def with_pin_used(slot: SlotData | None) -> SlotData:
    """The slot's code opened the door.

    That tells us nothing new about a slot already set or used, so it comes
    back equal and the caller has nothing to write.
    """
    slot = slot or _EMPTY
    return _record(slot["name"], slot["pin"] if slot["has_pin"] else PIN_USED)
