"""Warns while the standard Zigbee sensor for the last PIN code is turned on.

ZHA makes the sensor for every lock, turned off. Any administrator can turn
it on with no warning, and from then on the code to the door is a state
everyone who is logged in can read, and the recorder stores each one.

Everything here goes by the entity registry. The sensor's state is the code
itself, so nothing in this module or in repairs.py looks at a state.
"""
from __future__ import annotations

from collections.abc import Callable

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir

from .const import CONF_IEEE, DOMAIN
from .issues import entry_link
from .zha import find_pin_sensors, is_pin_sensor

ISSUE_PIN_SENSOR = "pin_sensor_enabled"


def pin_sensor_issue_id(entry: ConfigEntry) -> str:
    return f"{ISSUE_PIN_SENSOR}_{entry.entry_id}"


@callback
def delete_pin_sensor_issue(hass: HomeAssistant, entry: ConfigEntry) -> None:
    ir.async_delete_issue(hass, DOMAIN, pin_sensor_issue_id(entry))


@callback
def watch_pin_sensor(hass: HomeAssistant, entry: ConfigEntry) -> Callable[[], None]:
    """Keep the repair issue in step with the registry. Returns what stops it.

    The issue is left alone when the watch stops, so that an ignored one is
    still ignored after a reload. Across a restart Home Assistant remembers
    the Ignore by the issue's id.
    """
    registry = er.async_get(hass)
    known = _update_issue(hass, entry)

    @callback
    def _on_registry_updated(event: Event[er.EventEntityRegistryUpdatedData]) -> None:
        nonlocal known
        entity_id = event.data["entity_id"]
        registered = registry.async_get(entity_id)
        # A removed sensor is no longer in the registry to be recognised.
        if entity_id in known or (registered is not None and is_pin_sensor(registered)):
            known = _update_issue(hass, entry)

    return hass.bus.async_listen(er.EVENT_ENTITY_REGISTRY_UPDATED, _on_registry_updated)


@callback
def _update_issue(hass: HomeAssistant, entry: ConfigEntry) -> set[str]:
    """Raise the issue, or delete it. Returns the sensors there are, on or off."""
    sensors = find_pin_sensors(hass, entry.data[CONF_IEEE])
    turned_on = [sensor for sensor in sensors if sensor.disabled_by is None]
    if turned_on:
        # Not persistent: the setup after a restart raises it again.
        ir.async_create_issue(
            hass,
            DOMAIN,
            pin_sensor_issue_id(entry),
            data={"entry_id": entry.entry_id},
            is_fixable=True,
            is_persistent=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=ISSUE_PIN_SENSOR,
            translation_placeholders={
                "entity_name": ", ".join(_display_name(hass, sensor) for sensor in turned_on)
            },
            **entry_link(entry),
        )
    else:
        delete_pin_sensor_issue(hass, entry)
    return {sensor.entity_id for sensor in sensors}


def _display_name(hass: HomeAssistant, sensor: er.RegistryEntry) -> str:
    """The sensor's name with the device's in front, which tells two locks apart."""
    device = dr.async_get(hass).async_get(sensor.device_id) if sensor.device_id else None
    parts = [
        device and (device.name_by_user or device.name),
        sensor.name or sensor.original_name or sensor.entity_id,
    ]
    return " ".join(part for part in parts if part)
