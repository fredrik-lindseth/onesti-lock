"""The warning about ZHA's sensor for the last PIN code, on a real Home Assistant.

The sensor is a real entity on a zha platform, in the real registries, with a
code as its state. The fix flow runs over HTTP as the frontend does it, and
the history is deleted by the real recorder from a real database.

The code must turn up nowhere in what the integration says about it.
"""

from __future__ import annotations

import json
from http import HTTPStatus
from typing import Any

import pytest
from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.db_schema import States, StatesMeta
from homeassistant.components.recorder.util import session_scope
from homeassistant.components.sensor import SensorEntity
from homeassistant.config_entries import ConfigEntryDisabler, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.translation import async_get_translations
from homeassistant.setup import async_setup_component

from custom_components.onesti_lock.const import CONF_IEEE, CONF_MODEL, DOMAIN
from custom_components.onesti_lock.pin_sensor import ISSUE_PIN_SENSOR
from tests_ha.conftest import LOCK_IEEE, LOCK_MODEL, FakeDoorLockCluster, make_lock_proxy
from tests_ha.plugin import MockConfigEntry, MockEntityPlatform, get_diagnostics_for_config_entry

SECOND_IEEE = "00:0d:6f:00:55:66:77:88"
CODE = "83729164"
FLOW = "/api/repairs/issues/fix"
ON = None
OFF = er.RegistryEntryDisabler.INTEGRATION


@pytest.fixture
def mock_recorder_before_hass(recorder_db_url: str) -> None:
    """The recorder's database has to be there before Home Assistant is."""


@pytest.fixture
def zha_entry(hass: HomeAssistant, mock_zha) -> MockConfigEntry:
    entry = MockConfigEntry(domain="zha", state=ConfigEntryState.LOADED)
    entry.add_to_hass(hass)
    return entry


class ZhaSensor(SensorEntity):
    """What ZHA makes of the quirk's sensors: named by itself, on ZHA's device."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, ieee: str, name: str, key: str, value: str) -> None:
        self._attr_name = name
        self._attr_unique_id = f"{ieee}-11-257-{key}"
        self._attr_native_value = value
        self._attr_device_info = DeviceInfo(
            identifiers={("zha", ieee)}, connections={(dr.CONNECTION_ZIGBEE, ieee)}, name=f"Lock {ieee[-2:]}"
        )


async def _zha_sensors(
    hass: HomeAssistant,
    zha_entry: MockConfigEntry,
    ieee: str = LOCK_IEEE,
    *,
    disabled_by: er.RegistryEntryDisabler | None = ON,
) -> str:
    """ZHA's PIN code sensor and a harmless one. Returns the first one's entity id."""
    platform = MockEntityPlatform(hass, domain="sensor", platform_name="zha")
    platform.config_entry = zha_entry
    pin = ZhaSensor(ieee, "Last PIN code", "last_pin_code", CODE)
    pin._attr_entity_registry_enabled_default = disabled_by is None
    other = ZhaSensor(ieee, "Last action", "last_action", "unlock")
    await platform.async_add_entities([pin, other])
    await hass.async_block_till_done()
    entity_id = er.async_get(hass).async_get_entity_id("sensor", "zha", pin.unique_id)
    assert entity_id is not None
    return entity_id


def _entry(ieee: str = LOCK_IEEE) -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        version=2,
        minor_version=3,
        unique_id=ieee,
        title=f"Onesti Lock ({ieee[-11:]})",
        data={CONF_IEEE: ieee, CONF_MODEL: LOCK_MODEL},
        options={"slots": {}},
    )


async def _setup(hass: HomeAssistant, ieee: str = LOCK_IEEE) -> MockConfigEntry:
    entry = _entry(ieee)
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    return entry


def _issue_id(entry: MockConfigEntry) -> str:
    return f"{ISSUE_PIN_SENSOR}_{entry.entry_id}"


def _issue(hass: HomeAssistant, entry: MockConfigEntry) -> ir.IssueEntry | None:
    return ir.async_get(hass).async_get_issue(DOMAIN, _issue_id(entry))


async def _turn(
    hass: HomeAssistant, entity_id: str, disabled_by: er.RegistryEntryDisabler | None
) -> None:
    er.async_get(hass).async_update_entity(entity_id, disabled_by=disabled_by)
    await hass.async_block_till_done()


# -- The issue comes and goes --


async def test_a_sensor_that_is_on_raises_a_warning(hass: HomeAssistant, zha_entry) -> None:
    await _zha_sensors(hass, zha_entry)

    entry = await _setup(hass)

    issue = _issue(hass, entry)
    assert issue is not None
    assert issue.severity is ir.IssueSeverity.WARNING
    assert issue.is_fixable is True
    assert issue.is_persistent is False
    assert issue.translation_key == ISSUE_PIN_SENSOR
    assert issue.translation_placeholders == {"entity_name": "Lock 44 Last PIN code"}


async def test_the_issue_follows_the_registry(hass: HomeAssistant, zha_entry) -> None:
    """On, renamed, off with the device, on again and removed, with no reload."""
    entity_id = await _zha_sensors(hass, zha_entry, disabled_by=OFF)
    entry = await _setup(hass)
    before = entry.runtime_data
    assert _issue(hass, entry) is None

    await _turn(hass, entity_id, ON)
    assert _issue(hass, entry) is not None

    registry = er.async_get(hass)
    registry.async_update_entity(entity_id, name="Kode", new_entity_id="sensor.kode")
    await hass.async_block_till_done()
    assert _issue(hass, entry).translation_placeholders == {"entity_name": "Lock 44 Kode"}

    await _turn(hass, "sensor.kode", er.RegistryEntryDisabler.USER)
    assert _issue(hass, entry) is None

    await _turn(hass, "sensor.kode", ON)
    assert _issue(hass, entry) is not None

    registry.async_remove("sensor.kode")
    await hass.async_block_till_done()
    assert _issue(hass, entry) is None
    assert entry.runtime_data is before


async def test_a_sensor_zha_makes_later_is_found(hass: HomeAssistant, zha_entry) -> None:
    entry = await _setup(hass)
    assert _issue(hass, entry) is None

    await _zha_sensors(hass, zha_entry)

    assert _issue(hass, entry) is not None


async def test_other_sensors_do_not_count(hass: HomeAssistant, zha_entry) -> None:
    """ZHA's other sensors on the lock, and another integration's by the same key."""
    entity_id = await _zha_sensors(hass, zha_entry, disabled_by=OFF)
    entry = await _setup(hass)
    registry = er.async_get(hass)
    other = registry.async_get_or_create(
        "sensor",
        "other",
        "last_pin_code",
        config_entry=zha_entry,
        device_id=registry.async_get(entity_id).device_id,
    )
    await hass.async_block_till_done()

    assert other.disabled_by is None
    assert hass.states.get("sensor.lock_44_last_action") is not None
    assert _issue(hass, entry) is None

    await _turn(hass, entity_id, ON)
    assert _issue(hass, entry) is not None


async def test_two_locks_have_an_issue_each(hass: HomeAssistant, mock_zha, zha_entry) -> None:
    mock_zha.device_proxies[SECOND_IEEE] = make_lock_proxy()
    first_sensor = await _zha_sensors(hass, zha_entry)
    await _zha_sensors(hass, zha_entry, SECOND_IEEE)
    first, second = await _setup(hass), await _setup(hass, SECOND_IEEE)

    assert _issue(hass, first).translation_placeholders == {"entity_name": "Lock 44 Last PIN code"}
    assert _issue(hass, second).translation_placeholders == {"entity_name": "Lock 88 Last PIN code"}

    await _turn(hass, first_sensor, OFF)

    assert _issue(hass, first) is None
    assert _issue(hass, second) is not None


async def test_a_lock_that_is_gone_from_zha_is_still_checked(hass: HomeAssistant, mock_zha, zha_entry) -> None:
    """Its sensor and the stored codes are in Home Assistant all the same."""
    await _zha_sensors(hass, zha_entry)
    mock_zha.device_proxies = {}

    entry = await _setup(hass)

    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert _issue(hass, entry) is not None


# -- Ignore --


async def _ignored(hass: HomeAssistant, entry: MockConfigEntry) -> str:
    ir.async_ignore_issue(hass, DOMAIN, _issue_id(entry), True)
    dismissed = _issue(hass, entry).dismissed_version
    assert dismissed is not None
    return dismissed


async def test_ignore_survives_a_reload_of_either_integration(
    hass: HomeAssistant, mock_zha, zha_entry
) -> None:
    await _zha_sensors(hass, zha_entry)
    entry = await _setup(hass)
    dismissed = await _ignored(hass, entry)

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert (_issue(hass, entry).active, _issue(hass, entry).dismissed_version) == (True, dismissed)

    before = entry.runtime_data
    zha_entry.mock_state(hass, ConfigEntryState.NOT_LOADED)
    await hass.async_block_till_done()
    mock_zha.device_proxies = {LOCK_IEEE: make_lock_proxy(cluster=FakeDoorLockCluster())}
    zha_entry.mock_state(hass, ConfigEntryState.LOADED)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert entry.runtime_data is not before
    assert (_issue(hass, entry).active, _issue(hass, entry).dismissed_version) == (True, dismissed)


async def test_ignore_survives_a_restart(hass: HomeAssistant, hass_storage, zha_entry) -> None:
    """The issue registry goes to storage and back, as over a restart."""
    await _zha_sensors(hass, zha_entry)
    entry = await _setup(hass)
    dismissed = await _ignored(hass, entry)
    assert await hass.config_entries.async_unload(entry.entry_id)
    registry = ir.async_get(hass)
    # The test plugin loads the registries through a stand-in store.
    registry._store = ir.IssueRegistryStore(
        hass, ir.STORAGE_VERSION_MAJOR, ir.STORAGE_KEY, minor_version=ir.STORAGE_VERSION_MINOR
    )
    await registry._store.async_save(registry._data_to_save())
    assert CODE not in json.dumps(hass_storage[ir.STORAGE_KEY])
    registry.issues.clear()
    await registry.async_load()
    assert _issue(hass, entry).active is False

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert (_issue(hass, entry).active, _issue(hass, entry).dismissed_version) == (True, dismissed)


@pytest.mark.parametrize("how", ["removed", "disabled"])
async def test_the_issue_goes_with_the_entry(hass: HomeAssistant, zha_entry, how: str) -> None:
    await _zha_sensors(hass, zha_entry)
    entry = await _setup(hass)
    assert _issue(hass, entry) is not None

    if how == "removed":
        await hass.config_entries.async_remove(entry.entry_id)
    else:
        await hass.config_entries.async_set_disabled_by(entry.entry_id, ConfigEntryDisabler.USER)
    await hass.async_block_till_done()

    assert _issue(hass, entry) is None


# -- The fix flow, over HTTP --


async def _open(hass: HomeAssistant, client: Any, entry: MockConfigEntry) -> dict[str, Any]:
    response = await client.post(FLOW, json={"handler": DOMAIN, "issue_id": _issue_id(entry)})
    assert response.status == HTTPStatus.OK
    return await response.json()


async def _step(hass: HomeAssistant, client: Any, flow_id: str, data: dict[str, Any]) -> dict[str, Any]:
    response = await client.post(f"{FLOW}/{flow_id}", json=data)
    assert response.status == HTTPStatus.OK
    result = await response.json()
    await hass.async_block_till_done()
    return result


async def test_turning_the_sensor_off(hass: HomeAssistant, hass_client, zha_entry) -> None:
    """With no recorder there is no history to ask about."""
    assert await async_setup_component(hass, "repairs", {})
    entity_id = await _zha_sensors(hass, zha_entry)
    entry = await _setup(hass)
    client = await hass_client()

    menu = await _open(hass, client, entry)
    assert (menu["type"], menu["menu_options"]) == ("menu", ["turn_off", "ignore"])
    assert menu["description_placeholders"] == {"entity_name": "Lock 44 Last PIN code"}

    form = await _step(hass, client, menu["flow_id"], {"next_step_id": "turn_off"})
    assert (form["type"], form["step_id"], form["data_schema"]) == ("form", "turn_off", [])
    assert form["description_placeholders"] == {"entity_name": "Lock 44 Last PIN code"}
    assert er.async_get(hass).async_get(entity_id).disabled_by is None

    done = await _step(hass, client, menu["flow_id"], {})
    assert done["type"] == "create_entry"
    assert er.async_get(hass).async_get(entity_id).disabled_by is er.RegistryEntryDisabler.USER
    assert hass.states.get(entity_id) is None
    assert hass.states.get("sensor.lock_44_last_action") is not None
    assert _issue(hass, entry) is None


async def test_ignore_in_the_flow(hass: HomeAssistant, hass_client, zha_entry) -> None:
    assert await async_setup_component(hass, "repairs", {})
    entity_id = await _zha_sensors(hass, zha_entry)
    entry = await _setup(hass)
    client = await hass_client()
    menu = await _open(hass, client, entry)

    result = await _step(hass, client, menu["flow_id"], {"next_step_id": "ignore"})

    assert (result["type"], result["reason"]) == ("abort", "issue_ignored")
    assert _issue(hass, entry).dismissed_version is not None
    assert er.async_get(hass).async_get(entity_id).disabled_by is None


@pytest.mark.parametrize("choice", ["turn_off", "ignore"])
async def test_the_sensor_is_gone_before_the_choice(
    hass: HomeAssistant, hass_client, zha_entry, choice: str
) -> None:
    assert await async_setup_component(hass, "repairs", {})
    entity_id = await _zha_sensors(hass, zha_entry)
    entry = await _setup(hass)
    client = await hass_client()
    menu = await _open(hass, client, entry)
    er.async_get(hass).async_remove(entity_id)
    await hass.async_block_till_done()

    result = await _step(hass, client, menu["flow_id"], {"next_step_id": choice})

    assert (result["type"], result["reason"]) == ("abort", "sensor_gone")


async def test_the_entry_is_gone_before_the_choice(hass: HomeAssistant, hass_client, zha_entry) -> None:
    assert await async_setup_component(hass, "repairs", {})
    entity_id = await _zha_sensors(hass, zha_entry)
    entry = await _setup(hass)
    client = await hass_client()
    menu = await _open(hass, client, entry)
    await hass.config_entries.async_remove(entry.entry_id)

    result = await _step(hass, client, menu["flow_id"], {"next_step_id": "turn_off"})

    assert (result["type"], result["reason"]) == ("abort", "sensor_gone")
    assert er.async_get(hass).async_get(entity_id).disabled_by is None


async def test_only_an_administrator_gets_in(
    hass: HomeAssistant, hass_client, hass_read_only_access_token: str, zha_entry
) -> None:
    """Neither to a new flow nor to one an administrator has open."""
    assert await async_setup_component(hass, "repairs", {})
    entity_id = await _zha_sensors(hass, zha_entry)
    entry = await _setup(hass)
    admin, other = await hass_client(), await hass_client(hass_read_only_access_token)
    menu = await _open(hass, admin, entry)
    await _step(hass, admin, menu["flow_id"], {"next_step_id": "turn_off"})

    opened = await other.post(FLOW, json={"handler": DOMAIN, "issue_id": _issue_id(entry)})
    submitted = await other.post(f"{FLOW}/{menu['flow_id']}", json={})

    assert (opened.status, submitted.status) == (HTTPStatus.UNAUTHORIZED, HTTPStatus.UNAUTHORIZED)
    assert er.async_get(hass).async_get(entity_id).disabled_by is None

    await _step(hass, admin, menu["flow_id"], {})
    assert er.async_get(hass).async_get(entity_id).disabled_by is er.RegistryEntryDisabler.USER


# -- The history --


async def _stored(hass: HomeAssistant, entity_id: str) -> list[str | None]:
    """The states in the database, once the recorder has nothing left to do."""
    await hass.async_block_till_done()
    instance = get_instance(hass)
    await instance.async_block_till_done()

    def _read() -> list[str | None]:
        with session_scope(hass=hass, read_only=True) as session:
            rows = (
                session.query(States.state)
                .join(StatesMeta, States.metadata_id == StatesMeta.metadata_id)
                .filter(StatesMeta.entity_id == entity_id)
            )
            return [row.state for row in rows]

    return await instance.async_add_executor_job(_read)


@pytest.mark.parametrize("delete", [False, True])
async def test_the_history_goes_only_when_asked(
    hass: HomeAssistant, recorder_mock, hass_client, mock_zha, zha_entry, delete: bool
) -> None:
    assert await async_setup_component(hass, "repairs", {})
    mock_zha.device_proxies[SECOND_IEEE] = make_lock_proxy()
    entity_id = await _zha_sensors(hass, zha_entry)
    second = await _zha_sensors(hass, zha_entry, SECOND_IEEE)
    entry = await _setup(hass)
    client = await hass_client()
    assert CODE in await _stored(hass, entity_id)

    menu = await _open(hass, client, entry)
    form = await _step(hass, client, menu["flow_id"], {"next_step_id": "turn_off"})
    (field,) = form["data_schema"]
    assert (field["name"], field["type"], field["default"]) == ("delete_history", "boolean", False)
    done = await _step(hass, client, menu["flow_id"], {"delete_history": True} if delete else {})

    assert done["type"] == "create_entry"
    assert er.async_get(hass).async_get(entity_id).disabled_by is er.RegistryEntryDisabler.USER
    assert (CODE in await _stored(hass, entity_id)) is not delete
    # The other lock's codes and the lock's other sensors are not touched.
    assert CODE in await _stored(hass, second)
    assert "unlock" in await _stored(hass, "sensor.lock_44_last_action")


async def test_a_failed_deletion_is_said_with_the_sensor_off(
    hass: HomeAssistant, hass_client, zha_entry, caplog: pytest.LogCaptureFixture
) -> None:
    assert await async_setup_component(hass, "repairs", {})

    async def _fail(call: Any) -> None:
        raise HomeAssistantError(f"no luck with {CODE}")

    hass.services.async_register("recorder", "purge_entities", _fail)
    entity_id = await _zha_sensors(hass, zha_entry)
    entry = await _setup(hass)
    client = await hass_client()
    menu = await _open(hass, client, entry)
    await _step(hass, client, menu["flow_id"], {"next_step_id": "turn_off"})

    result = await _step(hass, client, menu["flow_id"], {"delete_history": True})

    assert (result["type"], result["reason"]) == ("abort", "history_not_deleted")
    assert result["description_placeholders"] == {"entity_ids": entity_id}
    assert er.async_get(hass).async_get(entity_id).disabled_by is er.RegistryEntryDisabler.USER
    assert _issue(hass, entry) is None
    ours = [r.getMessage() for r in caplog.records if r.name.startswith("custom_components.onesti_lock")]
    assert any("HomeAssistantError" in line for line in ours)
    assert CODE not in "\n".join(ours)


# -- The code itself --


async def test_the_code_is_in_nothing_we_say(
    hass: HomeAssistant, hass_client, zha_entry, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("DEBUG")
    assert await async_setup_component(hass, "repairs", {})
    assert await async_setup_component(hass, "diagnostics", {})
    entity_id = await _zha_sensors(hass, zha_entry)
    assert hass.states.get(entity_id).state == CODE
    entry = await _setup(hass)
    client = await hass_client()

    said = [repr(_issue(hass, entry))]
    said.append(json.dumps(await get_diagnostics_for_config_entry(hass, hass_client, entry)))
    menu = await _open(hass, client, entry)
    said += [json.dumps(menu)]
    said += [json.dumps(await _step(hass, client, menu["flow_id"], {"next_step_id": "turn_off"}))]
    said += [json.dumps(await _step(hass, client, menu["flow_id"], {}))]
    said += [r.getMessage() for r in caplog.records if r.name.startswith("custom_components.onesti_lock")]

    assert "Last PIN code" in said[0]
    assert CODE not in "\n".join(said)


@pytest.mark.parametrize("language", ["en", "nb", "sv", "da"])
async def test_the_texts_are_translated(hass: HomeAssistant, language: str) -> None:
    prefix = f"component.{DOMAIN}.issues.{ISSUE_PIN_SENSOR}."
    strings = await async_get_translations(hass, language, "issues", [DOMAIN])
    # A missing translation comes back in English.
    english = await async_get_translations(hass, "en", "issues", [DOMAIN])
    keys = {key for key in english if key.startswith(prefix)}
    assert {key.removeprefix(prefix) for key in keys} == {
        "title",
        "fix_flow.step.init.title",
        "fix_flow.step.init.description",
        "fix_flow.step.init.menu_options.turn_off",
        "fix_flow.step.init.menu_options.ignore",
        "fix_flow.step.turn_off.title",
        "fix_flow.step.turn_off.description",
        "fix_flow.step.turn_off.data.delete_history",
        "fix_flow.step.turn_off.data_description.delete_history",
        "fix_flow.step.turn_off.submit",
        "fix_flow.abort.issue_ignored",
        "fix_flow.abort.sensor_gone",
        "fix_flow.abort.history_not_deleted",
    }
    if language != "en":
        assert not [key for key in keys if strings[key] == english[key]]
    assert not [key for key in keys if "ZHA" in strings[key]]
    names = await async_get_translations(hass, language, "entity", [DOMAIN])
    activity = names[f"component.{DOMAIN}.entity.sensor.last_activity.name"]
    text = strings[f"{prefix}fix_flow.step.init.description"].format(entity_name="Lock Last PIN code")
    assert "Lock Last PIN code" in text
    assert activity in text
