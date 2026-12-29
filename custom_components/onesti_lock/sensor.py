"""Sensors for Onesti Lock: slot status and activity."""
from __future__ import annotations

import logging
from collections.abc import Container, Mapping
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import SensorEntity
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.restore_state import ExtraStoredData, RestoreEntity
from homeassistant.util import dt as dt_util

from .coordinator import OnestiConfigEntry, OnestiCoordinator
from .entity import OnestiEntity
from .localize import format_activity

_LOGGER = logging.getLogger(__name__)

# Zero means no limit. The sensors are push-based and have no actions, so
# there is nothing for HA to throttle.
PARALLEL_UPDATES = 0

# The keys update_activity writes. Restored data is filtered to these, so
# whatever an older or hand-edited restore cache holds never becomes an
# attribute.
_ACTIVITY_KEYS = ("user_name", "user_slot", "action", "source", "timestamp")

# The three numbers the lock reports about itself, as (unique_id key,
# translation key, key in coordinator.lock_capabilities). They describe
# the lock, not any one event, so each gets its own diagnostic sensor.
_CAPABILITY_SENSORS = (
    ("pin-users", "pin_users", "num_pin_users"),
    ("pin-length-min", "pin_length_min", "min_pin_length"),
    ("pin-length-max", "pin_length_max", "max_pin_length"),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: OnestiConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up Onesti Lock sensors."""
    coordinator = entry.runtime_data

    # The row starts at the first user slot, which follows the per-lock
    # reserved_slots option. Changing the option reloads the entry, and
    # this runs again with the new range. Slots outside it have a sensor
    # only while they hold a name or a PIN.
    row = coordinator.slot_row()
    extra = set(coordinator.extra_slots())
    slots = [*row, *sorted(extra)]

    entities: list[SensorEntity] = [OnestiSlotSensor(coordinator, entry, slot) for slot in slots]
    entities.append(OnestiActivitySensor(coordinator, entry))
    entities.extend(
        OnestiCapabilitySensor(coordinator, entry, key, translation_key, capability)
        for key, translation_key, capability in _CAPABILITY_SENSORS
    )

    @callback
    def _follow_extra_slots() -> None:
        """Add and remove sensors as slots outside the row fill and empty."""
        nonlocal extra
        # A PIN write outlives a reload, so it can finish while the platform
        # is being taken down. The setup that follows reads the slot itself.
        if entry.state is ConfigEntryState.UNLOAD_IN_PROGRESS:
            return
        current = set(coordinator.extra_slots())
        if current == extra:
            return
        added = sorted(current - extra)
        extra = current
        _remove_orphaned_slot_sensors(hass, entry, current.union(row))
        async_add_entities([OnestiSlotSensor(coordinator, entry, slot) for slot in added])

    # Registered before the sensors register theirs, so a sensor on its way
    # out is gone before it can write one last, nameless state.
    coordinator.add_listener(_follow_extra_slots)
    entry.async_on_unload(lambda: coordinator.remove_listener(_follow_extra_slots))

    async_add_entities(entities)
    _remove_orphaned_slot_sensors(hass, entry, slots)


def _remove_orphaned_slot_sensors(
    hass: HomeAssistant, entry: OnestiConfigEntry, slots: Container[int]
) -> None:
    """Drop registry entries for slot sensors that are not in slots.

    When reserved_slots moves, the row shifts: with 3 reserved it is 3-12,
    with 1 it is 1-10. A slot outside the row loses its sensor when its name
    and PIN are gone. Either entity would otherwise stay in the registry as
    unavailable forever. Each slot keeps its own unique_id, so a slot that is
    in both rows keeps its entity id and whatever the user customised on it.
    """
    registry = er.async_get(hass)
    # The same prefix OnestiEntity builds its unique ids from.
    prefix = f"{entry.entry_id}-slot-"
    for registry_entry in er.async_entries_for_config_entry(registry, entry.entry_id):
        unique_id = registry_entry.unique_id
        if registry_entry.domain != "sensor" or not unique_id.startswith(prefix):
            continue
        suffix = unique_id.removeprefix(prefix)
        if suffix.isdigit() and int(suffix) in slots:
            continue
        registry.async_remove(registry_entry.entity_id)


class OnestiSlotSensor(OnestiEntity, SensorEntity):
    """Sensor showing who occupies a lock slot."""

    def __init__(self, coordinator: OnestiCoordinator, entry: OnestiConfigEntry, slot: int) -> None:
        super().__init__(coordinator, f"slot-{slot}")
        self._slot = slot
        self._attr_translation_key = "slot"
        self._attr_translation_placeholders = {"slot": str(slot)}
        # Never set _attr_name here. HA checks it before the translation
        # key, so setting it as a fallback silently disables translated
        # entity names. Verified on a running instance: the activity
        # sensor showed the English _attr_name on a Norwegian server.

    @property
    def native_value(self) -> str:
        coordinator = self._coordinator
        slot_data = coordinator.get_slot(self._slot)
        if slot_data["name"] or slot_data["has_pin"]:
            # A PIN without a name reads "Slot 5", never vacant: the code
            # opens the door.
            return coordinator.get_slot_name(self._slot)
        return coordinator.strings.get("slot_vacant", "Vacant")

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        has_pin: bool | None = self._coordinator.get_slot(self._slot).get("has_pin", False)
        if not has_pin and self._slot < self._coordinator.setup_first_user_slot:
            # A master slot, never written from here, so there is no telling.
            has_pin = None
        return {
            "slot_id": self._slot,
            "has_pin": has_pin,
        }

    async def async_added_to_hass(self) -> None:
        self._coordinator.add_listener(self._handle_update)

    async def async_will_remove_from_hass(self) -> None:
        self._coordinator.remove_listener(self._handle_update)

    @callback
    def async_entity_id_changed(self, old_entity_id: str) -> None:
        """Rename in place; see OnestiEntity."""

    @callback
    def _handle_update(self) -> None:
        self.async_write_ha_state()


class OnestiCapabilitySensor(OnestiEntity, SensorEntity):
    """One number the lock reports about itself.

    Off by default: these are the same for every lock of a model and do
    not change once read, so they are worth having only when a PIN is
    refused and the limits need checking. No state class, since a
    capacity is not a measurement, and no stored data, since the answer
    already lives in the config entry options.
    """

    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_entity_registry_enabled_default = False

    def __init__(
        self,
        coordinator: OnestiCoordinator,
        entry: OnestiConfigEntry,
        key: str,
        translation_key: str,
        capability: str,
    ) -> None:
        super().__init__(coordinator, key)
        self._capability = capability
        self._attr_translation_key = translation_key

    @property
    def native_value(self) -> int | None:
        """The reported number, or None until the lock has answered."""
        value = self._coordinator.lock_capabilities.get(self._capability)
        return value if isinstance(value, int) else None


@dataclass
class ActivityExtraStoredData(ExtraStoredData):
    """The last activity, kept across restarts by the restore cache.

    Only the raw fields are stored, never the rendered state. native_value
    is built from them and the current strings on every write, so the
    sensor also comes back right after the server language changes.
    """

    activity: dict[str, Any]

    def as_dict(self) -> dict[str, Any]:
        return dict(self.activity)

    @classmethod
    def from_dict(cls, restored: Mapping[str, Any]) -> ActivityExtraStoredData | None:
        """The stored activity, or None when it cannot be one."""
        activity = {key: restored.get(key) for key in _ACTIVITY_KEYS}
        if not isinstance(activity["action"], str) or not isinstance(activity["source"], str):
            return None
        return cls(activity)


class OnestiActivitySensor(OnestiEntity, SensorEntity, RestoreEntity):
    """Sensor showing last lock activity with user name.

    The one entity here whose value comes from the lock rather than from
    Home Assistant's own storage, so the one that can go stale: a lock or
    unlock while no event listener is registered is never seen at all,
    and what is shown then is older than the door.
    """

    def __init__(self, coordinator: OnestiCoordinator, entry: OnestiConfigEntry) -> None:
        super().__init__(coordinator, "activity")
        self._attr_translation_key = "last_activity"
        self._activity: dict[str, Any] = {}

    @property
    def available(self) -> bool:
        """False while lock events cannot reach Home Assistant.

        A lock that is merely asleep stays available: see
        OnestiCoordinator.available.
        """
        return self._coordinator.available

    @property
    def native_value(self) -> str | None:
        if not self._activity:
            return None
        strings = self._coordinator.strings
        name = self._activity.get("user_name") or strings.get("unknown_user", "Unknown")
        return format_activity(
            strings,
            self._activity.get("action", "unknown"),
            self._activity.get("source", "unknown"),
            name,
        )

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        # Only the event. What the lock reports about itself has its own
        # diagnostic sensors, since it never changes with an event.
        return dict(self._activity) if self._activity else {}

    @property
    def extra_restore_state_data(self) -> ActivityExtraStoredData | None:
        if not self._activity:
            return None
        return ActivityExtraStoredData(self._activity)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if (extra := await self.async_get_last_extra_data()) is not None:
            restored = ActivityExtraStoredData.from_dict(extra.as_dict())
            if restored is not None:
                self._activity = restored.activity
        self._coordinator.set_activity_sensor(self)

    async def async_will_remove_from_hass(self) -> None:
        # The event listener lives until the entry unloads, which is after
        # the platform removed its entities. Without this, a lock event in
        # between would write state for an entity that is gone.
        self._coordinator.set_activity_sensor(None)
        await super().async_will_remove_from_hass()

    @callback
    def async_entity_id_changed(self, old_entity_id: str) -> None:
        """Rename in place; see OnestiEntity."""

    def update_activity(
        self,
        user_slot: int | None,
        action: str,
        source: str,
    ) -> None:
        """Called by coordinator when lock activity occurs."""
        user_name = None
        if user_slot is not None:
            user_name = self._coordinator.get_slot_name(user_slot)

        self._activity = {
            "user_name": user_name,
            "user_slot": user_slot,
            "action": action,
            "source": source,
            "timestamp": dt_util.utcnow().isoformat(),
        }
        self.async_write_ha_state()
