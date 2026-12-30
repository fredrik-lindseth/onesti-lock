"""Slot and activity sensors against a real Home Assistant.

The entry is set up through the real config entry machinery, with ZHA
mocked at the gateway proxy (see conftest.py). The coordinator, the
ZhaLockTransport and the event listener are the integration's own code.
Lock events enter the way zigpy delivers them: as attribute_report events
on the fake Door Lock cluster.

Run with `just test-ha minimum` and `just test-ha current`.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import EVENT_STATE_CHANGED, EntityCategory
from homeassistant.core import CALLBACK_TYPE, Event, HomeAssistant, State, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from custom_components.onesti_lock.const import (
    CONF_IEEE,
    CONF_RESERVED_SLOTS,
    DOMAIN,
    NUM_USER_SLOTS,
    SLOT_FIRST_USER,
)
from custom_components.onesti_lock.events import ATTR_OPERATION_EVENT
from tests_ha.conftest import (
    DEVICE_SLUG,
    DOORLOCK_CLUSTER_ID,
    LISTENER_PATHS,
    LOCK_IEEE,
    LOCK_MODEL,
    make_lock_proxy,
)
from tests_ha.plugin import (
    MockConfigEntry,
    async_mock_restore_state_shutdown_restart,
    mock_restore_cache_with_extra_data,
)

USER_SLOTS = range(SLOT_FIRST_USER, SLOT_FIRST_USER + NUM_USER_SLOTS)

# attrid 0x0100 payloads: source byte, action byte, user slot (uint16).
KARI_UNLOCKS_WITH_CODE = 0x02020005  # keypad, unlock, slot 5
AUTO_LOCK = 0x0A010000  # auto, lock, no user


def _add_entry(hass: HomeAssistant, slots: dict | None = None, **options) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=2,
        unique_id=LOCK_IEEE,
        title="Onesti Lock (11:22:33:44)",
        data={CONF_IEEE: LOCK_IEEE},
        options={"slots": slots or {}, **options},
    )
    entry.add_to_hass(hass)
    return entry


async def _setup_entry(hass: HomeAssistant, slots: dict | None = None, **options) -> MockConfigEntry:
    entry = _add_entry(hass, slots, **options)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def _coordinator(hass: HomeAssistant, entry: MockConfigEntry):
    return entry.runtime_data


def _cluster(mock_zha):
    return mock_zha.device_proxies[LOCK_IEEE].device.device.endpoints[11].in_clusters[DOORLOCK_CLUSTER_ID]


def _enabled_entities(hass: HomeAssistant, entry: MockConfigEntry) -> list:
    """The registry entries that have a state, so the disabled ones are left out."""
    entries = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    return [registry_entry for registry_entry in entries if not registry_entry.disabled]


def _unique_id(hass: HomeAssistant, unique_suffix: str) -> str:
    """A unique id of ours: the config entry id and a key.

    Every test here sets up one lock, so the entry is the one entry
    this integration has.
    """
    (entry,) = hass.config_entries.async_entries(DOMAIN)
    return f"{entry.entry_id}-{unique_suffix}"


def _entity_id(hass: HomeAssistant, unique_suffix: str) -> str:
    entity_id = er.async_get(hass).async_get_entity_id(
        "sensor", DOMAIN, _unique_id(hass, unique_suffix)
    )
    assert entity_id is not None, f"no sensor with unique_id suffix {unique_suffix!r}"
    return entity_id


async def _report(hass: HomeAssistant, mock_zha, attribute_id: int, raw_value) -> None:
    """Deliver an attribute report the way the installed zigpy does."""
    _cluster(mock_zha).deliver(attribute_id, raw_value)
    await hass.async_block_till_done()


# -- Platform --


async def test_platform_creates_eleven_enabled_entities(hass: HomeAssistant, mock_zha) -> None:
    entry = await _setup_entry(hass)

    entries = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    by_unique_id = {e.unique_id: e.entity_id for e in entries if not e.disabled}

    expected = {
        _unique_id(hass, f"slot-{slot}"): f"sensor.{DEVICE_SLUG}_slot_{slot}" for slot in USER_SLOTS
    }
    expected[_unique_id(hass, "activity")] = f"sensor.{DEVICE_SLUG}_last_activity"
    assert by_unique_id == expected
    for entity_id in expected.values():
        assert hass.states.get(entity_id) is not None


async def test_every_sensor_sits_on_one_device(hass: HomeAssistant, mock_zha) -> None:
    entry = await _setup_entry(hass)

    entries = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    device_ids = {e.device_id for e in entries}
    assert len(device_ids) == 1

    device = dr.async_get(hass).async_get(device_ids.pop())
    assert device.identifiers == {(DOMAIN, entry.entry_id)}
    assert device.name == f"{LOCK_MODEL} (3344)"
    assert device.manufacturer == "Onesti Products AS"


async def test_every_sensor_is_available_once_the_listener_is_registered(
    hass: HomeAssistant, mock_zha
) -> None:
    entry = await _setup_entry(hass)

    assert _coordinator(hass, entry).available is True
    for entity in _enabled_entities(hass, entry):
        assert hass.states.get(entity.entity_id).state != "unavailable", entity.entity_id


def _record_states(hass: HomeAssistant) -> tuple[list[tuple[str, str]], CALLBACK_TYPE]:
    """Collect every state our entities write, not just the one they end on."""
    written: list[tuple[str, str]] = []

    @callback
    def _on_state_changed(event: Event) -> None:
        new_state = event.data["new_state"]
        if new_state is not None and new_state.entity_id.startswith(f"sensor.{DEVICE_SLUG}"):
            written.append((new_state.entity_id, new_state.state))

    return written, hass.bus.async_listen(EVENT_STATE_CHANGED, _on_state_changed)


async def test_setup_and_reload_write_no_unavailable_state(
    hass: HomeAssistant, mock_zha
) -> None:
    """The listener registers after the platforms, and it must not show.

    The coordinator used to start unavailable and turn available a moment
    later, so every entity wrote one unavailable state on every startup,
    reload and options change. The recorder keeps those, and an automation
    watching for the lock going unavailable cried wolf on every restart.
    The end state was right the whole time, which is why nothing caught it.
    """
    written, unsub = _record_states(hass)
    entry = await _setup_entry(hass)

    assert written
    assert [pair for pair in written if pair[1] == "unavailable"] == []

    # Again on the way back from an unload, which is what a reload, an
    # options change and the ZHA watch all end in. The unload itself
    # writes one unavailable per entity, which is Home Assistant removing
    # them and not ours to avoid, so the recording starts after it.
    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    written.clear()
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    unsub()

    assert written
    assert [pair for pair in written if pair[1] == "unavailable"] == []


class _ClusterWithoutAnyHook:
    """A Door Lock cluster from a zigpy with neither listener hook.

    ZHA is up and lists the lock, so the coordinator starts available, and
    then the listener cannot register: the case the optimistic start has
    to correct.
    """

    endpoint = SimpleNamespace(endpoint_id=11)

    async def read_attributes(self, attributes):
        return {}, {}


@pytest.mark.parametrize("cluster_class", [_ClusterWithoutAnyHook], indirect=True)
async def test_activity_is_unavailable_when_the_listener_cannot_register(
    hass: HomeAssistant, mock_zha, caplog: pytest.LogCaptureFixture
) -> None:
    entry = await _setup_entry(hass)

    assert _coordinator(hass, entry).available is False
    assert hass.states.get(_entity_id(hass, "activity")).state == "unavailable"
    assert hass.states.get(_entity_id(hass, "slot-5")).state != "unavailable"
    # The repair issue and its ERROR name the missing piece. ZHA is
    # running, so the INFO line saying it is not would be false.
    assert "ZHA is not running" not in caplog.text


async def test_only_the_activity_sensor_goes_unavailable_without_a_listener(
    hass: HomeAssistant, mock_zha
) -> None:
    """No listener means no lock event arrives, so only that value goes stale.

    Slot names, PIN status and the lock's reported numbers are Home
    Assistant's own stored data. They are as true with ZHA down as with it
    up, and the options flow and the services still write them, so hiding
    them empties the user's dashboard for no reason.
    """
    entry = await _setup_entry(hass, slots={"5": {"name": "Kari", "has_pin": True}})
    coordinator = _coordinator(hass, entry)
    activity = _entity_id(hass, "activity")

    coordinator.set_available(False)
    await hass.async_block_till_done()

    assert hass.states.get(activity).state == "unavailable"
    for entity in _enabled_entities(hass, entry):
        if entity.entity_id == activity:
            continue
        assert hass.states.get(entity.entity_id).state != "unavailable", entity.entity_id
    slot_five = hass.states.get(_entity_id(hass, "slot-5"))
    assert slot_five.state == "Kari"
    assert slot_five.attributes["has_pin"] is True

    coordinator.set_available(True)
    await hass.async_block_till_done()

    for entity in _enabled_entities(hass, entry):
        assert hass.states.get(entity.entity_id).state != "unavailable", entity.entity_id


async def test_capability_sensors_stay_available_without_a_listener(
    hass: HomeAssistant, mock_zha
) -> None:
    """Their value is read out of entry.options, so ZHA cannot make it stale."""
    entry = await _setup_entry(hass)
    await _enable_capability_sensors(hass, entry)

    _coordinator(hass, entry).set_available(False)
    await hass.async_block_till_done()

    for suffix, value in CAPABILITY_SENSORS.items():
        assert hass.states.get(_entity_id(hass, suffix)).state == str(value)


# -- Slot sensors --


@pytest.mark.parametrize(("language", "vacant"), [("en", "Vacant"), ("nb", "Ledig")])
async def test_vacant_slot_sensor(hass: HomeAssistant, mock_zha, language: str, vacant: str) -> None:
    hass.config.language = language
    await _setup_entry(hass)

    state = hass.states.get(_entity_id(hass, "slot-4"))

    assert state.state == vacant
    assert state.attributes["slot_id"] == 4
    assert state.attributes["has_pin"] is False


async def test_named_slot_sensor_shows_name_and_pin(hass: HomeAssistant, mock_zha) -> None:
    await _setup_entry(hass, slots={"5": {"name": "Kari", "has_pin": True}})

    state = hass.states.get(_entity_id(hass, "slot-5"))

    assert state.state == "Kari"
    assert state.attributes["slot_id"] == 5
    assert state.attributes["has_pin"] is True


async def test_slot_listeners_registered_on_setup_and_removed_on_unload(hass: HomeAssistant, mock_zha) -> None:
    entry = await _setup_entry(hass)
    coordinator = _coordinator(hass, entry)

    # One per slot sensor for the slot data, one for the activity sensor,
    # which follows the coordinator for availability only, and one that adds
    # and removes the sensors outside the row.
    assert len(coordinator._listeners) == NUM_USER_SLOTS + 2

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.NOT_LOADED
    assert coordinator._listeners == []


# Slots that have never been used are not in storage. Each write below must
# create the slot instead of raising KeyError, and the sensor must follow.


async def test_naming_an_unused_slot_updates_its_sensor(hass: HomeAssistant, mock_zha) -> None:
    entry = await _setup_entry(hass)

    await _coordinator(hass, entry).set_slot_name(6, "Ola")
    await hass.async_block_till_done()

    state = hass.states.get(_entity_id(hass, "slot-6"))
    assert state.state == "Ola"
    assert state.attributes["has_pin"] is False
    assert entry.options["slots"]["6"]["name"] == "Ola"


async def test_set_pin_on_an_unused_slot_updates_its_sensor(hass: HomeAssistant, mock_zha, zha_commands) -> None:
    entry = await _setup_entry(hass)

    assert await _coordinator(hass, entry).set_pin(7, "Kari", "1234")
    await hass.async_block_till_done()

    assert [c["command"] for c in zha_commands] == [0x0005]
    state = hass.states.get(_entity_id(hass, "slot-7"))
    assert state.state == "Kari"
    assert state.attributes["has_pin"] is True
    assert entry.options["slots"]["7"]["has_pin"] is True


async def test_clear_pin_on_an_unused_slot_updates_its_sensor(hass: HomeAssistant, mock_zha, zha_commands) -> None:
    entry = await _setup_entry(hass)

    assert await _coordinator(hass, entry).clear_pin(8)
    await hass.async_block_till_done()

    assert [c["command"] for c in zha_commands] == [0x0007]
    state = hass.states.get(_entity_id(hass, "slot-8"))
    assert state.state == "Vacant"
    assert state.attributes["has_pin"] is False
    # Nothing is known about the slot, so nothing is stored for it.
    assert "8" not in entry.options["slots"]


# -- Activity sensor --


@pytest.mark.parametrize("cluster_class", LISTENER_PATHS, indirect=True)
@pytest.mark.parametrize(
    ("language", "expected"),
    [("en", "Kari unlocked with code"), ("nb", "Kari låste opp med kode")],
)
async def test_decoded_event_sets_activity_state(
    hass: HomeAssistant, mock_zha, language: str, expected: str
) -> None:
    """The end-to-end path, through both of zigpy's listener hooks."""
    hass.config.language = language
    await _setup_entry(hass, slots={"5": {"name": "Kari", "has_pin": True}})

    await _report(hass, mock_zha, ATTR_OPERATION_EVENT, KARI_UNLOCKS_WITH_CODE)

    state = hass.states.get(_entity_id(hass, "activity"))
    assert state.state == expected
    assert state.attributes["user_name"] == "Kari"
    assert state.attributes["user_slot"] == 5
    assert state.attributes["action"] == "unlock"
    assert state.attributes["source"] == "keypad"


@pytest.mark.parametrize("cluster_class", LISTENER_PATHS, indirect=True)
async def test_auto_lock_does_not_overwrite_activity(hass: HomeAssistant, mock_zha) -> None:
    await _setup_entry(hass, slots={"5": {"name": "Kari", "has_pin": True}})
    fired = []
    hass.bus.async_listen("onesti_lock_activity", fired.append)

    await _report(hass, mock_zha, ATTR_OPERATION_EVENT, KARI_UNLOCKS_WITH_CODE)
    await _report(hass, mock_zha, ATTR_OPERATION_EVENT, AUTO_LOCK)

    assert hass.states.get(_entity_id(hass, "activity")).state == "Kari unlocked with code"
    assert [e.data["source"] for e in fired] == ["keypad", "auto"]


async def test_update_activity_writes_state(hass: HomeAssistant, mock_zha) -> None:
    entry = await _setup_entry(hass)
    entity_id = _entity_id(hass, "activity")
    assert hass.states.get(entity_id).state == "unknown"

    _coordinator(hass, entry).update_activity(None, "lock", "zigbee")
    await hass.async_block_till_done()

    state = hass.states.get(entity_id)
    assert state.state == "Locked via Zigbee"
    assert state.attributes["user_name"] is None
    assert state.attributes["user_slot"] is None


async def test_activity_attributes_are_only_the_event(hass: HomeAssistant, mock_zha) -> None:
    """What the lock reports about itself moved to its own sensors."""
    entry = await _setup_entry(hass)
    assert _coordinator(hass, entry).lock_capabilities == {
        "num_pin_users": 50,
        "max_pin_length": 8,
        "min_pin_length": 4,
    }

    await _report(hass, mock_zha, ATTR_OPERATION_EVENT, KARI_UNLOCKS_WITH_CODE)

    attributes = hass.states.get(_entity_id(hass, "activity")).attributes
    assert attributes["action"] == "unlock"
    for key in ("num_pin_users", "max_pin_length", "min_pin_length"):
        assert key not in attributes


async def test_pin_report_never_reaches_activity_state(hass: HomeAssistant, mock_zha) -> None:
    """Attrid 0x0101 carries the PIN itself in BCD, and must be ignored."""
    await _setup_entry(hass, slots={"5": {"name": "Kari", "has_pin": True}})
    await _report(hass, mock_zha, ATTR_OPERATION_EVENT, KARI_UNLOCKS_WITH_CODE)
    before = hass.states.get(_entity_id(hass, "activity"))

    await _report(hass, mock_zha, 0x0101, 0x04123456)

    after = hass.states.get(_entity_id(hass, "activity"))
    assert after.state == before.state
    assert dict(after.attributes) == dict(before.attributes)
    assert not any("pin_code" in key for key in after.attributes)
    assert not any("123456" in str(value) for value in after.attributes.values())


async def test_activity_timestamp_is_utc(hass: HomeAssistant, mock_zha) -> None:
    """Aware and in UTC, whatever zone the server runs in."""
    await hass.config.async_set_time_zone("Europe/Oslo")
    await _setup_entry(hass, slots={"5": {"name": "Kari", "has_pin": True}})

    before = datetime.now().astimezone()
    await _report(hass, mock_zha, ATTR_OPERATION_EVENT, KARI_UNLOCKS_WITH_CODE)
    after = datetime.now().astimezone()

    timestamp = datetime.fromisoformat(hass.states.get(_entity_id(hass, "activity")).attributes["timestamp"])
    assert timestamp.utcoffset() == timedelta(0)
    assert before <= timestamp <= after


# -- Activity across restarts --

ACTIVITY_ENTITY_ID = f"sensor.{DEVICE_SLUG}_last_activity"
STORED_ACTIVITY = {
    "user_name": "Kari",
    "user_slot": 5,
    "action": "unlock",
    "source": "keypad",
    "timestamp": "2026-09-19T15:04:05.123456+00:00",
}


@pytest.mark.parametrize(
    ("language", "expected"),
    [("en", "Kari unlocked with code"), ("nb", "Kari låste opp med kode")],
)
async def test_activity_is_restored_from_the_raw_fields(
    hass: HomeAssistant, mock_zha, language: str, expected: str
) -> None:
    """The state is rebuilt in the current language, not copied from the cache."""
    # The entity was created while the server ran in English; the language
    # may have changed since.
    entry = _add_entry(hass)
    er.async_get(hass).async_get_or_create(
        "sensor",
        DOMAIN,
        f"{entry.entry_id}-activity",
        config_entry=entry,
        suggested_object_id=f"{DEVICE_SLUG}_last_activity",
    )
    hass.config.language = language
    mock_restore_cache_with_extra_data(
        hass, [(State(ACTIVITY_ENTITY_ID, "Kari unlocked with code"), STORED_ACTIVITY)]
    )

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    state = hass.states.get(ACTIVITY_ENTITY_ID)
    assert state.state == expected
    for key, value in STORED_ACTIVITY.items():
        assert state.attributes[key] == value


async def test_activity_survives_a_restart(hass: HomeAssistant, mock_zha) -> None:
    entry = await _setup_entry(hass, slots={"5": {"name": "Kari", "has_pin": True}})
    await _report(hass, mock_zha, ATTR_OPERATION_EVENT, KARI_UNLOCKS_WITH_CODE)
    before = hass.states.get(ACTIVITY_ENTITY_ID)

    # Dump the restore cache to storage and read it back, as a shutdown and
    # start would, then set the entry up again from scratch.
    await async_mock_restore_state_shutdown_restart(hass)
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    after = hass.states.get(ACTIVITY_ENTITY_ID)
    assert after.state == "Kari unlocked with code"
    assert after.attributes["timestamp"] == before.attributes["timestamp"]
    assert after.attributes["user_slot"] == 5


async def test_unusable_restore_data_leaves_the_sensor_unknown(hass: HomeAssistant, mock_zha) -> None:
    mock_restore_cache_with_extra_data(
        hass, [(State(ACTIVITY_ENTITY_ID, "whatever"), {"user_name": "Kari", "pin_code": "1234"})]
    )

    await _setup_entry(hass)

    state = hass.states.get(ACTIVITY_ENTITY_ID)
    assert state.state == "unknown"
    assert "pin_code" not in state.attributes


async def test_restored_data_is_filtered_to_known_fields(hass: HomeAssistant, mock_zha) -> None:
    mock_restore_cache_with_extra_data(
        hass, [(State(ACTIVITY_ENTITY_ID, "whatever"), {**STORED_ACTIVITY, "pin_code": "1234"})]
    )

    await _setup_entry(hass)

    assert "pin_code" not in hass.states.get(ACTIVITY_ENTITY_ID).attributes


# -- Activity sensor lifecycle --


async def test_activity_sensor_deregisters_on_unload(hass: HomeAssistant, mock_zha) -> None:
    entry = await _setup_entry(hass)
    coordinator = _coordinator(hass, entry)
    assert coordinator._activity_sensor is not None

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()

    assert coordinator._activity_sensor is None
    # An event arriving after the entities are gone reaches nothing.
    coordinator.update_activity(5, "unlock", "keypad")


async def test_activity_sensor_deregisters_when_its_entity_is_removed(hass: HomeAssistant, mock_zha) -> None:
    entry = await _setup_entry(hass)
    coordinator = _coordinator(hass, entry)
    entity_id = _entity_id(hass, "activity")

    er.async_get(hass).async_remove(entity_id)
    await hass.async_block_till_done()

    assert coordinator._activity_sensor is None
    await _report(hass, mock_zha, ATTR_OPERATION_EVENT, KARI_UNLOCKS_WITH_CODE)
    assert hass.states.get(entity_id) is None


# -- Slot row follows reserved_slots --


def _slot_unique_ids(hass: HomeAssistant, entry: MockConfigEntry) -> set[int]:
    prefix = f"{entry.entry_id}-slot-"
    return {
        int(e.unique_id.removeprefix(prefix))
        for e in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
        if e.unique_id.startswith(prefix)
    }


async def test_slot_row_starts_at_the_first_user_slot(hass: HomeAssistant, mock_zha) -> None:
    entry = await _setup_entry(hass, **{CONF_RESERVED_SLOTS: 1})

    assert _slot_unique_ids(hass, entry) == set(range(1, 1 + NUM_USER_SLOTS))
    assert hass.states.get(_entity_id(hass, "slot-1")).attributes["slot_id"] == 1


async def test_slot_sensors_outside_the_row_leave_the_registry(hass: HomeAssistant, mock_zha) -> None:
    """Moving from 3 reserved slots to 1 drops slots 11-12 and adds 1-2."""
    entry = await _setup_entry(hass)
    registry = er.async_get(hass)
    slot_3_entity_id = _entity_id(hass, "slot-3")
    slot_12_entity_id = _entity_id(hass, "slot-12")
    activity_entity_id = _entity_id(hass, "activity")

    hass.config_entries.async_update_entry(entry, options={**entry.options, CONF_RESERVED_SLOTS: 1})
    await hass.async_block_till_done()
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()

    assert _slot_unique_ids(hass, entry) == set(range(1, 1 + NUM_USER_SLOTS))
    assert registry.async_get(slot_12_entity_id) is None
    assert hass.states.get(slot_12_entity_id) is None
    # A slot in both rows keeps its entity, and the activity sensor is untouched.
    assert _entity_id(hass, "slot-3") == slot_3_entity_id
    assert _entity_id(hass, "activity") == activity_entity_id


async def test_cleanup_only_touches_this_entrys_slot_sensors(hass: HomeAssistant, mock_zha) -> None:
    entry = _add_entry(hass, **{CONF_RESERVED_SLOTS: 1})
    registry = er.async_get(hass)
    stale = registry.async_get_or_create(
        "sensor", DOMAIN, f"{entry.entry_id}-slot-12", config_entry=entry
    )
    other = registry.async_get_or_create("sensor", DOMAIN, "some-other-lock-slot-12")

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert registry.async_get(stale.entity_id) is None
    assert registry.async_get(other.entity_id) is not None


async def test_slot_attributes_have_no_has_rfid(hass: HomeAssistant, mock_zha) -> None:
    """RFID and fingerprint cannot be detected over Zigbee, so it is not shown."""
    await _setup_entry(hass, slots={"5": {"name": "Kari", "has_pin": True, "has_rfid": True}})

    attributes = hass.states.get(_entity_id(hass, "slot-5")).attributes

    assert "has_rfid" not in attributes
    assert attributes["has_pin"] is True


# -- Sensors outside the row, for slots with a name or a PIN (issue #10) --

ROW = set(USER_SLOTS)


async def test_known_slots_outside_the_row_have_a_sensor(hass: HomeAssistant, mock_zha) -> None:
    entry = await _setup_entry(
        hass,
        slots={
            "666": {"name": "Kari", "has_pin": True},
            "999": {"name": "Ola", "has_pin": False},
            # What clear_slot leaves behind: neither a name nor a PIN.
            "500": {"name": "", "has_pin": False},
        },
    )

    assert _slot_unique_ids(hass, entry) == ROW | {666, 999}
    entity_id = _entity_id(hass, "slot-666")
    assert entity_id == f"sensor.{DEVICE_SLUG}_slot_666"
    state = hass.states.get(entity_id)
    assert state.state == "Kari"
    assert state.attributes["slot_id"] == 666
    assert state.attributes["has_pin"] is True
    registry = er.async_get(hass)
    assert (
        registry.async_get(entity_id).device_id
        == registry.async_get(_entity_id(hass, "slot-3")).device_id
    )


async def test_naming_a_slot_adds_its_sensor_and_unnaming_removes_it(
    hass: HomeAssistant, mock_zha, zha_commands
) -> None:
    entry = await _setup_entry(hass)
    coordinator = _coordinator(hass, entry)
    before = {e.unique_id: e.entity_id for e in _enabled_entities(hass, entry)}
    listeners = len(coordinator._listeners)

    await coordinator.set_slot_name(666, "Kari")
    await hass.async_block_till_done()

    entity_id = _entity_id(hass, "slot-666")
    assert hass.states.get(entity_id).state == "Kari"
    # No reload: the coordinator is the same one, and nothing went to the lock.
    assert _coordinator(hass, entry) is coordinator
    assert zha_commands == []

    await coordinator.set_slot_name(666, "Ola")
    await hass.async_block_till_done()
    assert hass.states.get(entity_id).state == "Ola"

    written, unsub = _record_states(hass)
    await coordinator.set_slot_name(666, "")
    await hass.async_block_till_done()
    unsub()

    # Removed without a last state on the way out.
    assert [state for written_id, state in written if written_id == entity_id] == []
    assert hass.states.get(entity_id) is None
    assert er.async_get(hass).async_get(entity_id) is None
    assert {e.unique_id: e.entity_id for e in _enabled_entities(hass, entry)} == before
    assert len(coordinator._listeners) == listeners


async def test_the_sensor_stays_until_both_name_and_pin_are_gone(
    hass: HomeAssistant, mock_zha, zha_commands
) -> None:
    entry = await _setup_entry(hass)
    coordinator = _coordinator(hass, entry)

    assert await coordinator.set_pin(20, "Kari", "1234")
    await hass.async_block_till_done()
    entity_id = _entity_id(hass, "slot-20")
    assert hass.states.get(entity_id).attributes["has_pin"] is True

    assert await coordinator.clear_pin(20)
    await hass.async_block_till_done()
    assert hass.states.get(entity_id).state == "Kari"
    assert hass.states.get(entity_id).attributes["has_pin"] is False

    assert await coordinator.clear_slot(20)
    await hass.async_block_till_done()
    assert hass.states.get(entity_id) is None
    assert _slot_unique_ids(hass, entry) == ROW


async def test_a_slot_with_only_a_pin_is_not_called_vacant(hass: HomeAssistant, mock_zha) -> None:
    await _setup_entry(hass, slots={"666": {"name": "", "has_pin": True}})

    assert hass.states.get(_entity_id(hass, "slot-666")).state == "Slot 666"


@pytest.mark.parametrize(("language", "with_pin", "vacant"), [("en", "Slot 5", "Vacant"), ("sv", "Plats 5", "Ledig")])
async def test_a_slot_in_the_row_with_only_a_pin_is_not_called_vacant(
    hass: HomeAssistant, mock_zha, zha_commands, language: str, with_pin: str, vacant: str
) -> None:
    """The code opens the door, whether or not anyone named the slot."""
    hass.config.language = language
    entry = await _setup_entry(hass, slots={"5": {"name": "", "has_pin": True}})
    entity_id = _entity_id(hass, "slot-5")

    state = hass.states.get(entity_id)
    assert state.state == with_pin
    assert state.attributes["has_pin"] is True

    assert await _coordinator(hass, entry).clear_pin(5)
    await hass.async_block_till_done()
    assert hass.states.get(entity_id).state == vacant


async def test_emptying_a_slot_in_the_row_keeps_its_sensor(
    hass: HomeAssistant, mock_zha, zha_commands
) -> None:
    entry = await _setup_entry(hass, slots={"5": {"name": "Kari", "has_pin": True}})

    assert await _coordinator(hass, entry).clear_slot(5)
    await hass.async_block_till_done()

    assert hass.states.get(_entity_id(hass, "slot-5")).state == "Vacant"
    assert _slot_unique_ids(hass, entry) == ROW


async def test_unnaming_and_naming_in_one_go_leaves_a_working_sensor(
    hass: HomeAssistant, mock_zha, caplog: pytest.LogCaptureFixture
) -> None:
    """The old entity must be off the platform before the new one goes on."""
    entry = await _setup_entry(hass, slots={"666": {"name": "Kari", "has_pin": False}})
    coordinator = _coordinator(hass, entry)
    entity_id = _entity_id(hass, "slot-666")

    await coordinator.set_slot_name(666, "")
    await coordinator.set_slot_name(666, "Ola")
    await hass.async_block_till_done()

    assert _entity_id(hass, "slot-666") == entity_id
    assert hass.states.get(entity_id).state == "Ola"
    assert "does not generate unique IDs" not in caplog.text


async def test_a_named_reserved_slot_has_a_sensor_with_the_pin_unknown(
    hass: HomeAssistant, mock_zha
) -> None:
    """The slot holds a master code Home Assistant has never set or read."""
    entry = await _setup_entry(hass)

    await _coordinator(hass, entry).set_slot_name(0, "Kari")
    await hass.async_block_till_done()

    assert _slot_unique_ids(hass, entry) == ROW | {0}
    state = hass.states.get(_entity_id(hass, "slot-0"))
    assert state.state == "Kari"
    assert state.attributes["has_pin"] is None


async def test_moving_the_row_keeps_the_sensor_of_a_named_slot(hass: HomeAssistant, mock_zha) -> None:
    entry = await _setup_entry(hass, slots={"12": {"name": "Kari", "has_pin": False}})
    entity_id = _entity_id(hass, "slot-12")
    er.async_get(hass).async_update_entity(entity_id, name="Cleaner")

    hass.config_entries.async_update_entry(entry, options={**entry.options, CONF_RESERVED_SLOTS: 1})
    await hass.async_block_till_done()

    assert _slot_unique_ids(hass, entry) == set(range(1, 11)) | {12}
    assert _entity_id(hass, "slot-12") == entity_id
    assert er.async_get(hass).async_get(entity_id).name == "Cleaner"
    assert hass.states.get(entity_id).state == "Kari"


async def test_a_sensor_outside_the_row_survives_a_reload(hass: HomeAssistant, mock_zha) -> None:
    entry = await _setup_entry(hass)
    await _coordinator(hass, entry).set_slot_name(666, "Kari")
    await hass.async_block_till_done()
    registry = er.async_get(hass)
    registry.async_update_entity(_entity_id(hass, "slot-666"), new_entity_id="sensor.cleaner")

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()

    assert _entity_id(hass, "slot-666") == "sensor.cleaner"
    assert hass.states.get("sensor.cleaner").state == "Kari"
    # And the new setup is the one that follows the slot from here.
    await _coordinator(hass, entry).set_slot_name(666, "")
    await hass.async_block_till_done()
    assert hass.states.get("sensor.cleaner") is None


async def test_a_write_finishing_during_the_unload_adds_no_sensor(hass: HomeAssistant, mock_zha) -> None:
    """A PIN write outlives the reload it runs through; the next setup has the slot."""
    entry = await _setup_entry(hass)
    coordinator = _coordinator(hass, entry)
    unload_platforms = hass.config_entries.async_unload_platforms

    async def unload_then_write(*args):
        result = await unload_platforms(*args)
        await coordinator.set_slot_name(666, "Kari")
        return result

    with patch.object(hass.config_entries, "async_unload_platforms", unload_then_write):
        assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert _slot_unique_ids(hass, entry) == ROW

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(_entity_id(hass, "slot-666")).state == "Kari"


async def test_two_locks_each_keep_their_own_sensors(hass: HomeAssistant, mock_zha) -> None:
    second_ieee = "00:0d:6f:00:55:66:77:88"
    mock_zha.device_proxies[second_ieee] = make_lock_proxy()
    first = await _setup_entry(hass)
    second = MockConfigEntry(
        domain=DOMAIN,
        version=2,
        unique_id=second_ieee,
        data={CONF_IEEE: second_ieee},
        options={"slots": {"666": {"name": "Ola", "has_pin": False}}},
    )
    second.add_to_hass(hass)
    assert await hass.config_entries.async_setup(second.entry_id)
    await hass.async_block_till_done()

    await _coordinator(hass, first).set_slot_name(999, "Kari")
    await hass.async_block_till_done()
    assert _slot_unique_ids(hass, first) == ROW | {999}
    assert _slot_unique_ids(hass, second) == ROW | {666}

    await _coordinator(hass, first).set_slot_name(999, "")
    await hass.async_block_till_done()
    assert _slot_unique_ids(hass, first) == ROW
    assert _slot_unique_ids(hass, second) == ROW | {666}


async def test_reconfigure_to_a_new_module_keeps_the_sensor(hass: HomeAssistant, mock_zha) -> None:
    second_ieee = "00:0d:6f:00:55:66:77:88"
    mock_zha.device_proxies[second_ieee] = make_lock_proxy(model="NimlyCodePRO")
    entry = await _setup_entry(hass, slots={"666": {"name": "Kari", "has_pin": True}})
    entity_id = _entity_id(hass, "slot-666")

    result = await entry.start_reconfigure_flow(hass)
    await hass.config_entries.flow.async_configure(result["flow_id"], {"device": second_ieee})
    await hass.async_block_till_done()

    assert _coordinator(hass, entry).ieee == second_ieee
    assert _slot_unique_ids(hass, entry) == ROW | {666}
    assert _entity_id(hass, "slot-666") == entity_id
    assert hass.states.get(entity_id).state == "Kari"


# -- Capability sensors --

# What the fake cluster reports (0x0012=50, 0x0017=8, 0x0018=4), by the
# unique_id suffix of the sensor that shows it.
CAPABILITY_SENSORS = {
    "pin-users": 50,
    "pin-length-min": 4,
    "pin-length-max": 8,
}


async def _enable_capability_sensors(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Turn the three sensors on the way a user does, and reload for them."""
    registry = er.async_get(hass)
    for suffix in CAPABILITY_SENSORS:
        registry.async_update_entity(_entity_id(hass, suffix), disabled_by=None)
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()


async def test_capability_sensors_are_diagnostic_and_off_by_default(hass: HomeAssistant, mock_zha) -> None:
    """They describe the lock, not what it is doing, so they stay out of the way."""
    await _setup_entry(hass)
    registry = er.async_get(hass)

    for suffix in CAPABILITY_SENSORS:
        registry_entry = registry.async_get(_entity_id(hass, suffix))
        assert registry_entry.disabled_by is er.RegistryEntryDisabler.INTEGRATION
        assert registry_entry.entity_category is EntityCategory.DIAGNOSTIC
        assert hass.states.get(registry_entry.entity_id) is None


async def test_enabled_capability_sensors_show_what_the_lock_reported(hass: HomeAssistant, mock_zha) -> None:
    entry = await _setup_entry(hass)

    await _enable_capability_sensors(hass, entry)

    for suffix, value in CAPABILITY_SENSORS.items():
        assert hass.states.get(_entity_id(hass, suffix)).state == str(value)


async def test_capability_sensors_have_no_value_until_the_lock_answers(hass: HomeAssistant, mock_zha) -> None:
    """The lock sleeps, so the first read usually goes unanswered."""
    cluster = _cluster(mock_zha)

    async def asleep(attributes):
        raise TimeoutError

    cluster.read_attributes = asleep
    entry = await _setup_entry(hass)
    await _enable_capability_sensors(hass, entry)

    assert _coordinator(hass, entry).lock_capabilities == {}
    for suffix in CAPABILITY_SENSORS:
        assert hass.states.get(_entity_id(hass, suffix)).state == "unknown"

    # A lock event means the radio is awake, so the read is tried again.
    del cluster.read_attributes
    await _report(hass, mock_zha, ATTR_OPERATION_EVENT, KARI_UNLOCKS_WITH_CODE)

    for suffix, value in CAPABILITY_SENSORS.items():
        assert hass.states.get(_entity_id(hass, suffix)).state == str(value)
