"""The fix flow for the repair issue in pin_sensor.py.

Home Assistant opens a fixable issue straight in its flow, where there is no
Ignore button, so the flow starts with a menu that has one. Only
administrators get this far: Home Assistant refuses everyone else at the
flow's own address.
"""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from homeassistant.components.repairs import RepairsFlow
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir

from .const import CONF_IEEE, DOMAIN
from .zha import find_pin_sensors

# See config_flow.py for why the type check sees another schema library.
if TYPE_CHECKING:
    import probatio as vol
    from homeassistant.components.repairs import RepairsFlowResult
else:
    import voluptuous as vol

_LOGGER = logging.getLogger(__name__)

FIELD_DELETE_HISTORY = "delete_history"


async def async_create_fix_flow(
    hass: HomeAssistant, issue_id: str, data: dict[str, str | int | float | None] | None
) -> RepairsFlow:
    """Called by Home Assistant when someone opens a fixable issue of ours."""
    return PinSensorFlow(str((data or {})["entry_id"]))


class PinSensorFlow(RepairsFlow):
    """Turn the PIN code sensor off, and delete its history if asked to."""

    def __init__(self, entry_id: str) -> None:
        self._entry_id = entry_id

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> RepairsFlowResult:
        return self.async_show_menu(
            step_id="init",
            menu_options=["turn_off", "ignore"],
            description_placeholders=self._placeholders(),
        )

    async def async_step_ignore(self, user_input: dict[str, Any] | None = None) -> RepairsFlowResult:
        registry = ir.async_get(self.hass)
        if registry.async_get_issue(DOMAIN, self.issue_id) is None:
            return self.async_abort(reason="sensor_gone")
        registry.async_ignore(DOMAIN, self.issue_id, True)
        return self.async_abort(reason="issue_ignored")

    async def async_step_turn_off(self, user_input: dict[str, Any] | None = None) -> RepairsFlowResult:
        sensors = self._sensors()
        if not sensors:
            return self.async_abort(reason="sensor_gone")
        if user_input is None:
            return self.async_show_form(
                step_id="turn_off",
                data_schema=vol.Schema(
                    {vol.Required(FIELD_DELETE_HISTORY, default=False): bool}
                    if self.hass.services.has_service("recorder", "purge_entities")
                    else {}
                ),
                description_placeholders=self._placeholders(),
            )

        registry = er.async_get(self.hass)
        for sensor in sensors:
            if sensor.disabled_by is None:
                registry.async_update_entity(
                    sensor.entity_id, disabled_by=er.RegistryEntryDisabler.USER
                )
        if user_input.get(FIELD_DELETE_HISTORY):
            # Turned off first, so that no code is stored after the deletion.
            entity_ids = [sensor.entity_id for sensor in sensors]
            try:
                await self.hass.services.async_call(
                    "recorder", "purge_entities", {"entity_id": entity_ids}, blocking=True
                )
            except Exception as err:  # noqa: BLE001 - the sensor is off, and that has to be said
                _LOGGER.warning(
                    "Could not delete the history of %s: %s", ", ".join(entity_ids), type(err).__name__
                )
                return self.async_abort(
                    reason="history_not_deleted",
                    description_placeholders={"entity_ids": ", ".join(entity_ids)},
                )
        return self.async_create_entry(data={})

    def _sensors(self) -> list[er.RegistryEntry]:
        entry = self.hass.config_entries.async_get_entry(self._entry_id)
        return find_pin_sensors(self.hass, entry.data[CONF_IEEE]) if entry else []

    def _placeholders(self) -> dict[str, str] | None:
        issue = ir.async_get(self.hass).async_get_issue(DOMAIN, self.issue_id)
        return issue.translation_placeholders if issue else None
