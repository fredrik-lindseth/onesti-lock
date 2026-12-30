"""Base class for the entities Onesti Lock creates."""
from __future__ import annotations

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity

from .const import CONF_MODEL, DOMAIN, MANUFACTURER
from .coordinator import OnestiCoordinator
from .zha import find_zha_device

# HA 2026.8 added via_device_id to DeviceInfo, the device id itself,
# next to via_device, an identifier tuple the registry resolved, and made
# a connection unique within one config entry in the same release; 2026.9
# dropped via_device from the typed fields. The field tells the two
# registries apart. __annotations__ is the check that holds on both
# shapes DeviceInfo has had: a TypedDict through 2026.10 and a dataclass
# from 2026.11, where __optional_keys__ is only a compatibility shim.
HAS_VIA_DEVICE_ID = "via_device_id" in DeviceInfo.__annotations__


def device_name(ieee: str, model: str) -> str:
    """What the lock's device is called, with two of them side by side.

    The model alone does not tell two locks of the same model apart, so
    the last four characters of the IEEE address come with it. They are
    what ZHA's device page shows last under Zigbee info, and the config
    entry title ends in the same four, written with a colon between.
    """
    tail = ieee.replace(":", "")[-4:]
    return f"{model} ({tail})" if model else f"Onesti Lock ({tail})"


def build_device_info(hass: HomeAssistant, coordinator: OnestiCoordinator) -> DeviceInfo:
    """The device the lock's entities hang on.

    identifiers are keyed on the config entry, not on the IEEE address:
    a replaced Connect Module changes the address, and the reconfigure
    flow points the entry at the new one without throwing the device and
    its entities away.

    The zigbee connection ZHA registers the lock with is carried only
    from HA 2026.8, where a connection is unique within one config entry:
    the two devices stay apart, and the link is made explicitly with
    ZHA's device as the one this hangs off. Through 2026.7 the same
    connection was unique across config entries, so the registry would
    fold this device into ZHA's row. That row is ZHA's to delete: it
    removes the whole thing when the lock leaves the network or the user
    removes the device, and our sensors, their names, areas and restore
    data would go with it. So on those releases the device stands alone,
    which is also what every release up to 1.4.0 gave.
    """
    ieee = coordinator.ieee
    model = str(coordinator.entry.data.get(CONF_MODEL) or "") or None
    identifiers = {(DOMAIN, coordinator.entry.entry_id)}
    name = device_name(ieee, model or "")
    # An empty set is what the registry makes of a missing connections
    # field on every release, so the older one needs no shape of its own.
    connections = {(dr.CONNECTION_ZIGBEE, ieee.lower())} if HAS_VIA_DEVICE_ID else set()
    zha_device = find_zha_device(hass, ieee) if HAS_VIA_DEVICE_ID else None
    # Whole constructions rather than one filled in afterwards: from 2026.11
    # DeviceInfo is a dataclass, and item assignment on it is a
    # compatibility layer HA means to remove. via_device_id is left out
    # rather than set to None while ZHA has no device for the lock yet,
    # since None tells the registry to drop a link it already holds, and
    # before 2026.8 the registry rejects the key outright.
    if zha_device is None:
        return DeviceInfo(
            identifiers=identifiers,
            connections=connections,
            name=name,
            manufacturer=MANUFACTURER,
            model=model,
            serial_number=ieee,
        )
    return DeviceInfo(
        identifiers=identifiers,
        connections=connections,
        name=name,
        manufacturer=MANUFACTURER,
        model=model,
        serial_number=ieee,
        via_device_id=zha_device.id,
    )


class OnestiEntity(Entity):
    """An entity on the Onesti Lock device of one lock.

    Every unique_id is the config entry id followed by a per-entity key,
    and the entity registry holds users' entities by it, so the format
    must not change. Never set _attr_name here or in a subclass: HA checks
    it before the translation key, which silently disables translated
    names.

    Available, deliberately, whatever ZHA is doing. Almost everything
    these entities show is Home Assistant's own stored data in
    entry.options: slot names, whether a slot holds a code, what the lock
    once reported about itself. None of it goes stale because the Zigbee
    stack is down, and all of it is still writable through the options
    flow and the services. Only a value that ZHA keeps up to date can go
    unavailable, and the activity sensor is the one that does; it
    overrides this with OnestiCoordinator.available.
    """

    _attr_has_entity_name = True
    # Everything arrives through the coordinator's listeners. The default is
    # True, and Home Assistant then runs a poll timer for the platform.
    _attr_should_poll = False

    def __init__(self, coordinator: OnestiCoordinator, key: str) -> None:
        self._coordinator = coordinator
        self._attr_unique_id = f"{coordinator.entry.entry_id}-{key}"
        self._attr_device_info = build_device_info(coordinator.hass, coordinator)

    async def async_added_to_hass(self) -> None:
        """Follow the coordinator.

        A subclass that registers its own listener (the slot sensors do,
        for slot data) may skip this; one that calls super() is written
        again whenever the coordinator's data or availability changes.
        """
        await super().async_added_to_hass()
        self._coordinator.add_listener(self._handle_coordinator_update)

    async def async_will_remove_from_hass(self) -> None:
        self._coordinator.remove_listener(self._handle_coordinator_update)
        await super().async_will_remove_from_hass()

    @callback
    def async_entity_id_changed(self, old_entity_id: str) -> None:
        """Nothing to move: the coordinator holds the entity, not its id.

        Defining this is what lets Home Assistant from 2026.12 rename the
        entity in place instead of removing and adding it again. It has to
        stand in every class that defines async_added_to_hass or
        async_will_remove_from_hass, so the sensors repeat it. Older releases
        never call it, and their Entity has no method to pass it on to.
        """

    @callback
    def _handle_coordinator_update(self) -> None:
        self.async_write_ha_state()
