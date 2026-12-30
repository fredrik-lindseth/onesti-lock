"""The slot a dialog showed, to be compared with the slot it is about to change.

Pure logic with no Home Assistant import. A dialog can stand open for days,
and a command can wait a long while for a sleeping lock. The coordinator makes
a SlotTarget when the slot is shown, the dialog hands it back, and the
coordinator compares it with a new one right before anything is sent.
"""
from __future__ import annotations

from dataclasses import dataclass, replace

from .slot_state import SlotData, with_pin_used


def same_address(one: str, other: str) -> bool:
    """Whether two IEEE addresses are the same module, however they are spelled."""
    return one.lower() == other.lower()


@dataclass(frozen=True, slots=True)
class SlotTarget:
    """One slot on one module, as it was at one moment.

    Two are equal only when nothing has happened in between. The revision is
    what tells one "Guest" from the next: it counts the operations that may
    have given the slot another user or another code, whatever they left
    behind. An unlock is not one of them.
    """

    ieee: str
    slot: int
    revision: int
    seen: SlotData

    def same_user(self, now: SlotTarget) -> bool:
        """Whether the slot still belongs to the user who was shown.

        Unlike equality this lets an unlock pass: it says that the code works,
        not that it is someone else's.
        """
        return now in (self, replace(self, seen=with_pin_used(self.seen)))
