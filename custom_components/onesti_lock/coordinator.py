"""Coordinator for Onesti Lock: slot data and PIN operations."""
from __future__ import annotations

import asyncio
import logging
from collections import Counter
from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, Any
from weakref import WeakKeyDictionary, WeakSet

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from . import notifier, pin_rules, slot_state
from .const import CONF_IEEE, DEFAULT_SLOT, MAX_SLOTS, PIN_UNKNOWN
from .slot_state import SlotData
from .slot_target import SlotTarget, same_address
from .zha import Delivery, SendOutcome, ZhaLockTransport, is_zha_loaded

if TYPE_CHECKING:
    from .sensor import OnestiActivitySensor

_LOGGER = logging.getLogger(__name__)

# Options key for what the lock reported about itself. Present only once the
# lock has answered, so its presence is what marks the read as done.
OPTION_CAPABILITIES = "capabilities"

# The config entries whose loss of lock events has been logged, so the
# loss is logged once and the return once. It cannot live on the
# coordinator, because ZHA coming back reloads the entry: the coordinator
# that logged the loss is gone by the time the one that takes over can
# report the return. The entry object is what does survive that reload,
# and Home Assistant drops it when the entry is removed, so a weak set
# keyed on it follows the entry's life with nothing to clean up. Keyed on
# the IEEE instead, a lock removed while ZHA was down and added again
# later reported its events "arriving again" with no loss ever logged.
_LOSS_LOGGED: WeakSet[ConfigEntry] = WeakSet()

# One PIN operation at a time per lock. The options flow and the services can
# both write, and interleaved sends and saves would let local state end up
# describing the older of two writes. Keyed on the entry for the same reason
# as above: a write keeps running through a reload, and the coordinator that
# takes over has to wait for it.
_PIN_LOCKS: WeakKeyDictionary[ConfigEntry, asyncio.Lock] = WeakKeyDictionary()

# Per slot, how many operations may have given it another user or another code.
# The stored slot cannot tell: a new guest under the old guest's name leaves it
# as it was. Only open dialogs compare the count, and none of them outlives
# Home Assistant, so it is not stored. Keyed on the entry because dialogs and
# waiting writes do outlive a reload.
_REVISIONS: WeakKeyDictionary[ConfigEntry, Counter[int]] = WeakKeyDictionary()


class OnestiCoordinator:
    """Manages slot data and PIN operations for one Nimly lock."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: OnestiConfigEntry,
        transport: ZhaLockTransport | None = None,
    ) -> None:
        self.hass = hass
        self.entry = entry
        self.ieee: str = entry.data[CONF_IEEE]
        # Tests inject a fake with the same methods.
        self.transport = transport or ZhaLockTransport(hass, self.ieee)
        self._slots: dict[str, SlotData] = {}
        self._listeners: list[Callable[[], None]] = []
        self._activity_sensor: OnestiActivitySensor | None = None
        self._pin_lock = _PIN_LOCKS.setdefault(entry, asyncio.Lock())
        self._revisions = _REVISIONS.setdefault(entry, Counter())
        # Serialises capability reads, so a refresh asked for while one is in
        # flight waits for it and then finds the answer already stored.
        self._capabilities_lock = asyncio.Lock()
        stored_capabilities = self.entry.options.get(OPTION_CAPABILITIES)
        self.capabilities_final = isinstance(stored_capabilities, Mapping)
        self.lock_capabilities: dict[str, Any] = (
            dict(stored_capabilities) if isinstance(stored_capabilities, Mapping) else {}
        )
        # Populated from async_setup_entry: reading the translation files is
        # blocking IO and this constructor runs on the event loop.
        self.strings: Mapping[str, str] = {}
        # The entry data this setup was built from. Only the reconfigure
        # flow writes entry.data once the entry is loaded, and any change
        # it makes reloads the entry (see the update listener in
        # __init__.py). Nothing is built from the options, so writing them
        # reloads nothing.
        self.setup_data: dict[str, Any] = dict(entry.data)
        # The zigpy cluster the event listener is registered on, or None.
        # A ZHA reload replaces it, which __init__.py watches for.
        self._listened_cluster: Any = None
        # The listener is registered a moment after the platforms are
        # forwarded, so a coordinator that starts unavailable makes every
        # entity write one unavailable state and then the real one, on
        # every startup, reload and options change. That reaches the
        # recorder and fires state-change automations. Starting from
        # whether ZHA is up is the same answer the listener is about to
        # give, and async_setup_entry corrects it when it is not: it
        # cannot register the listener without ZHA, and says so.
        self._available = is_zha_loaded(hass)
        self._load_slots()

    # -- Availability --

    @property
    def listened_cluster(self) -> Any:
        """The zigpy cluster the event listener sits on, or None."""
        return self._listened_cluster

    @listened_cluster.setter
    def listened_cluster(self, cluster: Any) -> None:
        """Record the cluster, and let availability follow it.

        events.py assigns this when it has registered the listener, which
        is the moment lock events start arriving.
        """
        self._listened_cluster = cluster
        self.set_available(cluster is not None)

    @property
    def available(self) -> bool:
        """Whether lock events can reach Home Assistant right now.

        True once the event listener is registered on a cluster, false
        while ZHA is not running or its internals were missing.

        Only the activity sensor reads this, because it is the only entity
        whose value comes from the lock. The slot and capability sensors
        show Home Assistant's own stored data, which is as true with ZHA
        down as with it up, and still writable through the options flow
        and the services.

        A sleeping lock stays available either way: a command that times
        out on a sleeping radio says nothing about whether events arrive.
        """
        return self._available

    def set_available(self, available: bool, *, quiet: bool = False) -> None:
        """Set whether lock events reach us, and tell the entities.

        Logs one INFO line when they stop and one when they are back, and
        never the same one twice in a row. The flag is per config entry
        and not per coordinator, since ZHA coming back reloads the entry
        and the return is reported by a new coordinator.

        quiet leaves the log out of it entirely, for the caller that has
        already said more than this could: ZHA internals missing is an
        ERROR naming the piece, and "ZHA is not running" would be false
        there.
        """
        changed = available is not self._available
        self._available = available
        if not quiet:
            self._log_availability(available)
        if changed:
            self._notify_listeners()

    def _log_availability(self, available: bool) -> None:
        if available:
            if self.entry in _LOSS_LOGGED:
                _LOSS_LOGGED.discard(self.entry)
                _LOGGER.info("Lock events for %s are arriving again, ZHA is running", self.ieee)
        elif self.entry not in _LOSS_LOGGED:
            _LOSS_LOGGED.add(self.entry)
            _LOGGER.info("Lock events for %s stopped, ZHA is not running", self.ieee)

    def _load_slots(self) -> None:
        """Load slot data from config entry options.

        Only loads slots that have been used. No pre-allocation.
        get_slot() returns DEFAULT_SLOT for unknown slots.

        Called again right before every change, since the entry outlives the
        coordinator. An options-flow write keeps running through a reload
        (the dialog must not lose a code the lock already took), so the
        coordinator it started on can save after the reload built a new one.
        Without the re-read, that new coordinator's next save would write its
        own older view back over the change. Nothing suspends between the
        re-read and the save, so the two are one step on the event loop.
        """
        self._slots = slot_state.load_slots(self.entry.options.get("slots", {}))

    def _put_slot(self, slot: int, data: SlotData) -> None:
        """Replace a slot, or drop it when there is nothing left to know."""
        if slot_state.is_known(data):
            self._slots[str(slot)] = data
        else:
            self._slots.pop(str(slot), None)

    def _save_slots(self) -> None:
        """Persist slot data to config entry options.

        The slot dicts are copied because async_update_entry only writes to
        .storage when the new options compare unequal to entry.options.
        Handing HA the live _slots dict makes entry.options alias it, so
        every later in-place change compares equal and is never persisted.
        """
        self.hass.config_entries.async_update_entry(
            self.entry,
            options={
                **self.entry.options,
                "slots": {k: dict(v) for k, v in self._slots.items()},
            },
        )
        # After a reload during a write, this is the coordinator the write
        # started on and the entry has another one. That one is what the
        # sensors read, so it takes the change over instead of showing the
        # slot as it was until something else writes.
        if (current := self._current()) is not self:
            current.adopt_stored_slots()

    def _current(self) -> OnestiCoordinator:
        """The coordinator the entry has now: another one after a reload."""
        current = getattr(self.entry, "runtime_data", None)
        return current if isinstance(current, OnestiCoordinator) else self

    def adopt_stored_slots(self) -> None:
        """Take over slot data another coordinator on this entry just saved."""
        self._load_slots()
        self._notify_listeners()

    # -- Slot data access --

    def get_slot(self, slot: int) -> SlotData:
        """Get a copy of the slot data.

        Always a copy, never the live inner dict: a caller mutating the
        return value would change _slots without going through _save_slots
        or notifying listeners, the same silent-aliasing class as the
        _save_slots persistence bug. Vacant slots already returned a fresh
        copy; this makes the contract symmetric.
        """
        return slot_state.normalize(self._slots.get(str(slot), DEFAULT_SLOT))

    def slot_target(self, slot: int) -> SlotTarget:
        """The slot as it is now, for a dialog to show and hand back as `seen`."""
        return SlotTarget(self.ieee, slot, self._revisions[slot], self.get_slot(slot))

    def get_slot_name(self, slot: int) -> str:
        """Get human-readable name for slot."""
        if name := self.get_slot(slot)["name"]:
            return name
        if slot == 0:
            # Slot 0 is the master code on every model, so an unnamed
            # master unlock reads "Master unlocked with code", not "Slot 0".
            # Slots 1-2 are only master on some models (issue #6).
            return self.strings.get("slot_fallback_master", "Master")
        return self.strings.get("slot_fallback_name", "Slot {slot}").format(slot=slot)

    def max_user_slot(self) -> int:
        """Highest slot set_pin should accept for this lock."""
        return pin_rules.max_user_slot(self.lock_capabilities)

    def first_user_slot(self) -> int:
        """Lowest slot PIN writes and clears may touch on this lock."""
        return pin_rules.first_user_slot(self.entry.options)

    def known_slots(self) -> list[int]:
        """Every slot with a name or a PIN we know of, master slots included.

        These are the slots that have a sensor. Read from storage only. The
        lock is never asked, since every request costs battery, so a code set
        on the keypad or in an app is unknown until someone uses it or names
        its slot.
        A stored key that is no slot on the lock is left out.
        """
        return [
            slot
            for slot in range(MAX_SLOTS)
            if (data := self._slots.get(str(slot))) and slot_state.is_known(data)
        ]

    def slot_to_replace(self, slot: int, name: str) -> SlotTarget | None:
        """What we know of a slot that a new PIN would replace, or None.

        A slot cleared from here that keeps its name is free to fill again.
        """
        data = self.get_slot(slot)
        if data["has_pin"] or (
            data["name"] and (data["pin"] == PIN_UNKNOWN or data["name"] != name)
        ):
            return self.slot_target(slot)
        return None

    # The checks before a PIN operation run with _pin_lock held. A sleeping
    # lock can keep a write waiting for a long while, and the settings, the
    # lock's own limits and the slot can all change meanwhile. services.py and
    # the options flow check the limits too, to answer without the wait.
    #
    # They are not repeated before the transport's second attempt. The first
    # may have reached the lock, and the second is the same command again. Only
    # whether the lock is still ours is checked again, once it has answered.

    def _is_our_lock(self) -> bool:
        """Whether the entry still exists and points at this module.

        A reload with the same address is no change: the write goes on.
        """
        entry = self.hass.config_entries.async_get_entry(self.entry.entry_id)
        return entry is not None and same_address(entry.data[CONF_IEEE], self.ieee)

    def _check_lock(self, seen: SlotTarget | None = None) -> None:
        """Refuse when the lock is gone, or is not the one the user was shown."""
        if not self._is_our_lock() or (seen and not same_address(seen.ieee, self.ieee)):
            raise pin_rules.LockGoneError(sent=False)

    def _check_writable(self, slot: int, last: int = MAX_SLOTS - 1) -> None:
        """Refuse reserved master slots, and slots above last.

        Slot 0 is never written from Home Assistant, whoever calls. A clear
        may go above the reported capacity, as it does no harm there.
        """
        first = self.first_user_slot()
        if not first <= slot <= last:
            raise pin_rules.SlotOutOfRangeError(slot, first, last)

    def _check_same_user(self, slot: int, seen: SlotTarget) -> None:
        """Refuse a slot that may have another user than the one shown."""
        self._load_slots()
        if not seen.same_user(self.slot_target(slot)):
            raise pin_rules.SlotChangedError(slot)

    async def set_slot_name(self, slot: int, name: str) -> None:
        """Set name for a slot (does not send ZCL command).

        An empty name removes the name, and with it the slot unless we know
        of a PIN on it.

        Another name counts as another user. For a code set at the lock the
        name is all we know about whose it is, so renaming the slot is how a
        change of user there is told to us. The same name again changes nothing.
        """
        self._load_slots()
        stored = self._slots.get(str(slot))
        if stored is None and not name:
            return
        if stored is None or stored["name"] != name:
            self._revisions[slot] += 1
        self._put_slot(slot, slot_state.with_name(stored, name))
        self._save_slots()
        self._notify_listeners()

    def mark_pin_used(self, slot: int) -> None:
        """Remember that the code on a slot just opened the door.

        Sends nothing. A slot already set or used is left alone, so a code in
        daily use is written once and not at every unlock.

        This counts during and right after a clear too. send() takes some
        failures to read the lock's answer as delivered, and then an unlock is
        the only sign that the code still works.

        Nothing suspends between the read and the save, so this cannot land in
        the middle of a PIN operation's own save.
        """
        self._load_slots()
        stored = self._slots.get(str(slot))
        used = slot_state.with_pin_used(stored)
        if used == stored:
            return
        self._put_slot(slot, used)
        self._save_slots()
        self._notify_listeners()

    def forget_slot(self, slot: int, *, seen: SlotTarget | None = None) -> None:
        """Drop the name and PIN status of a slot, master slots included.

        Sends nothing, so a code on the lock keeps working, and using it
        brings the slot back.

        seen is the slot as the user was shown it. If it may have another user
        now, this raises SlotChangedError. A slot already gone is no error.
        """
        self._check_lock(seen)
        self._load_slots()
        if str(slot) not in self._slots:
            return
        if seen is not None:
            self._check_same_user(slot, seen)
        del self._slots[str(slot)]
        self._revisions[slot] += 1
        self._save_slots()
        self._notify_listeners()

    # -- Activity sensor --

    def set_activity_sensor(self, sensor: OnestiActivitySensor | None) -> None:
        """Register the activity sensor for updates."""
        self._activity_sensor = sensor

    def update_activity(self, user_slot: int | None, action: str, source: str) -> None:
        """Update the activity sensor."""
        if self._activity_sensor:
            self._activity_sensor.update_activity(user_slot, action, source)

    def notify_activity(self, decoded: Mapping[str, Any], *, system_lock: bool) -> None:
        """Tell the channels the user chose. Returns at once and never raises."""
        notifier.notify_activity(self.hass, self.entry, self.strings, decoded, system_lock=system_lock)

    def wake_echo_pending(self) -> bool:
        """Whether a Zigbee lock event now may be our own auto-wake's echo."""
        return self.transport.wake_echo_pending()

    # -- Lock capabilities --

    async def async_refresh_capabilities(self) -> None:
        """Read what the lock reports about itself, until it has answered once.

        The lock sleeps, so a read at startup usually goes unanswered. This
        runs again after every command that reached the lock and on every
        attribute report, when the radio is known to be awake. Once the lock
        has answered, even with nothing, the answer is stored in the entry
        options and every later call returns at once.
        """
        if self.capabilities_final:
            return
        async with self._capabilities_lock:
            if self.capabilities_final:
                return
            capabilities = await self.transport.read_capabilities()
            # The answer of a module that has been replaced meanwhile says
            # nothing about the one the entry has now.
            if capabilities is None or not self._is_our_lock():
                return
            self.lock_capabilities = dict(capabilities)
            self.capabilities_final = True
            self.hass.config_entries.async_update_entry(
                self.entry,
                options={
                    **self.entry.options,
                    OPTION_CAPABILITIES: dict(capabilities),
                },
            )
            _LOGGER.debug("Lock %s reported capabilities %s", self.ieee, capabilities)
        # Outside the lock: the diagnostic sensors show these numbers and
        # have nothing to show until the lock has answered once.
        self._notify_listeners()

    def schedule_capability_refresh(self) -> None:
        """Run async_refresh_capabilities in the background, if still needed.

        Tied to the config entry, so an unload cancels a read in flight.
        """
        if self.capabilities_final:
            return
        self.entry.async_create_background_task(
            self.hass,
            self.async_refresh_capabilities(),
            f"onesti_lock capability refresh {self.ieee}",
        )

    # -- PIN operations --

    async def _send(self, command: int, params: dict[str, Any]) -> SendOutcome:
        """Send through the transport, then use the awake radio.

        Raises LockGoneError when the entry was removed or got another module
        while the command was out. The old module may have taken it, but what
        the entry stores is about the new one, so nothing is saved.

        A lock that answered, whether it accepted the command or refused
        it, has its radio awake right now, the one moment a capability read
        is likely to be answered.
        """
        outcome = await self.transport.send(command, params)
        # Without an answer the lock may still have taken the command. Only a
        # refusal leaves the slot as it was for certain.
        if outcome.delivery is not Delivery.REJECTED:
            self._revisions[params["user_id"]] += 1
        if not self._is_our_lock():
            raise pin_rules.LockGoneError(sent=True)
        if outcome.lock_answered:
            self.schedule_capability_refresh()
        return outcome

    # Each PIN operation returns the transport's outcome, and local state
    # changes only when it was delivered. A refusal leaves the slot as the
    # lock still has it. The exception is a set that got no answer: a cleared
    # slot may have a code after it, so its status becomes unknown.
    # One that is refused here raises an error from pin_rules and sends nothing.
    #
    # `seen` is the slot as a dialog showed it to the user, from slot_target().
    # The services leave it out, and then the slot is written whatever it holds.

    async def set_pin(
        self, slot: int, name: str, code: str, *, seen: SlotTarget | None = None
    ) -> SendOutcome:
        """Set PIN code for a slot.

        With seen, a slot that has come to hold something else to replace
        raises SlotChangedError. One emptied since is filled.
        """
        async with self._pin_lock:
            self._check_lock(seen)
            # After a reload, what the lock reports reaches only the new one.
            capabilities = self._current().lock_capabilities
            self._check_writable(slot, pin_rules.max_user_slot(capabilities))
            if not pin_rules.is_valid_pin(code, capabilities):
                raise pin_rules.InvalidPinError(*pin_rules.pin_length_range(capabilities))
            self._load_slots()
            if seen is not None and self.slot_to_replace(slot, name) not in (None, seen):
                raise pin_rules.SlotChangedError(slot)
            outcome = await self._send(
                0x0005,
                {
                    "user_id": slot,
                    "user_status": 1,  # Enabled
                    "user_type": 0,  # Unrestricted
                    "pin_code": code,
                },
            )
            if outcome.delivered:
                self._load_slots()
                self._put_slot(slot, slot_state.with_pin_set(name))
                self._save_slots()
                self._notify_listeners()
            elif outcome.delivery is Delivery.UNREACHED:
                self._load_slots()
                stored = self._slots.get(str(slot))
                unconfirmed = slot_state.with_pin_unconfirmed(stored)
                if stored is not None and unconfirmed != stored:
                    self._put_slot(slot, unconfirmed)
                    self._save_slots()
                    self._notify_listeners()
            return outcome

    async def clear_pin(self, slot: int, *, seen: SlotTarget | None = None) -> SendOutcome:
        """Clear PIN code for a slot, with seen only if its user is the same."""
        async with self._pin_lock:
            self._check_lock(seen)
            self._check_writable(slot)
            if seen is not None:
                self._check_same_user(slot, seen)
            outcome = await self._send(
                0x0007,
                {"user_id": slot},
            )
            if outcome.delivered:
                self._load_slots()
                self._put_slot(slot, slot_state.with_pin_cleared(self._slots.get(str(slot))))
                self._save_slots()
                self._notify_listeners()
            return outcome

    async def clear_slot(self, slot: int) -> SendOutcome:
        """Clear all credentials and name for a slot."""
        async with self._pin_lock:
            self._check_lock()
            self._check_writable(slot)
            outcome = await self._send(
                0x0007,
                {"user_id": slot},
            )
            if outcome.delivered:
                # Local state only follows a command the lock took. Wiping
                # the slot after a failed or refused send would show it as
                # vacant while the lock still accepts the old code.
                self._load_slots()
                self._slots.pop(str(slot), None)
                self._save_slots()
                self._notify_listeners()
            return outcome

    # -- Listener pattern for sensors --

    def add_listener(self, callback: Callable[[], None]) -> None:
        """Register a callback for slot data changes."""
        self._listeners.append(callback)

    def remove_listener(self, callback: Callable[[], None]) -> None:
        """Remove a callback."""
        self._listeners = [cb for cb in self._listeners if cb != callback]

    def _notify_listeners(self) -> None:
        """Notify all listeners of data change.

        A listener can add or remove slot sensors, and with them their
        listeners. A removed one must not write state for an entity that is
        gone, and an added one has just had its first state written.
        """
        for callback in list(self._listeners):
            if callback in self._listeners:
                callback()


# The entry's runtime_data is its coordinator. HA drops runtime_data on
# unload, so nothing outlives the entry that owns it.
type OnestiConfigEntry = ConfigEntry[OnestiCoordinator]
