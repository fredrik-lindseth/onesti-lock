"""The unlock notification blueprint, run by Home Assistant's own automation.

The events go in at the lock's cluster and the notifications come out at the
notify action, so the trigger, the conditions and the texts are tried against
the activity sensor as it really behaves.
"""

from __future__ import annotations

import asyncio
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_mock_service

from custom_components.onesti_lock.const import CONF_IEEE, CONF_MODEL, DOMAIN
from custom_components.onesti_lock.events import ATTR_OPERATION_EVENT
from tests_ha.conftest import DEVICE_SLUG, LOCK_IEEE, LOCK_MODEL, lock_cluster

BLUEPRINT = Path(__file__).resolve().parents[1] / "blueprints/automation/unlock_activity_notify.yaml"
ACTIVITY_ENTITY_ID = f"sensor.{DEVICE_SLUG}_last_activity"
AUTOMATION_ENTITY_ID = "automation.unlock"

KARI_UNLOCKS = 0x02020005  # keypad, unlock, slot 5
OLA_UNLOCKS = 0x03020006  # fingerprint, unlock, slot 6
KARI_LOCKS = 0x02010005  # keypad, lock, slot 5
AUTO_LOCK = 0x0A010000  # auto, lock, no user


@pytest.fixture
def zha_entry(hass: HomeAssistant, mock_zha) -> MockConfigEntry:
    entry = MockConfigEntry(domain="zha", state=ConfigEntryState.LOADED)
    entry.add_to_hass(hass)
    return entry


@pytest.fixture
async def lock(hass: HomeAssistant, mock_zha, zha_entry) -> SimpleNamespace:
    """A lock that has reported once, since a first report is not notified."""
    slots = {"5": {"name": "Kari", "has_pin": True}, "6": {"name": "Ola", "has_pin": True}}
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=2,
        minor_version=3,
        unique_id=LOCK_IEEE,
        data={CONF_IEEE: LOCK_IEEE, CONF_MODEL: LOCK_MODEL},
        options={"slots": slots},
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    def report(value: int) -> None:
        lock_cluster(mock_zha).deliver(ATTR_OPERATION_EVENT, value)

    report(KARI_LOCKS)
    await hass.async_block_till_done()
    return SimpleNamespace(entry=entry, report=report)


async def _automation(hass: HomeAssistant, tmp_path: Path, **inputs) -> None:
    """An automation from the blueprint file, imported as a user has it."""
    folder = tmp_path / "blueprints/automation/onesti_lock"
    folder.mkdir(parents=True)
    shutil.copy(BLUEPRINT, folder / BLUEPRINT.name)
    hass.config.config_dir = str(tmp_path)
    config = {
        "alias": "unlock",
        "use_blueprint": {
            "path": f"onesti_lock/{BLUEPRINT.name}",
            "input": {"activity_sensor": ACTIVITY_ENTITY_ID, "notify_service": "notify.phone", **inputs},
        },
    }
    assert await async_setup_component(hass, "automation", {"automation": [config]})
    await hass.async_block_till_done()
    assert hass.states.get(AUTOMATION_ENTITY_ID).state == "on"


def _messages(calls: list[ServiceCall]) -> list[str]:
    return [call.data["message"] for call in calls]


async def test_the_same_person_twice_gives_two_notifications(hass: HomeAssistant, lock, tmp_path) -> None:
    calls = async_mock_service(hass, "notify", "phone")
    await _automation(hass, tmp_path)

    for _ in range(2):
        lock.report(KARI_UNLOCKS)
        await hass.async_block_till_done()

    assert _messages(calls) == ["Kari unlocked via keypad"] * 2
    assert calls[0].data["title"] == "Door lock: unlock"


async def test_an_unlock_during_a_slow_notification_is_not_lost(hass: HomeAssistant, lock, tmp_path) -> None:
    """Each run also names the person it was started for, not the latest."""
    sent: list[str] = []
    release = asyncio.Event()

    async def _slow(call: ServiceCall) -> None:
        await release.wait()
        sent.append(call.data["message"])

    hass.services.async_register("notify", "phone", _slow)
    await _automation(hass, tmp_path)

    lock.report(KARI_UNLOCKS)
    lock.report(OLA_UNLOCKS)
    await asyncio.sleep(0)
    release.set()
    await hass.async_block_till_done()

    assert sent == ["Kari unlocked via keypad", "Ola unlocked via fingerprint"]


@pytest.mark.parametrize("only_unlock", [True, False])
async def test_a_sensor_going_away_and_back_is_silent(
    hass: HomeAssistant, lock, zha_entry: MockConfigEntry, tmp_path, only_unlock: bool
) -> None:
    calls = async_mock_service(hass, "notify", "phone")
    lock.report(KARI_UNLOCKS)
    await hass.async_block_till_done()
    await _automation(hass, tmp_path, only_unlock=only_unlock)

    zha_entry.mock_state(hass, ConfigEntryState.NOT_LOADED)
    await hass.async_block_till_done()
    assert hass.states.get(ACTIVITY_ENTITY_ID).state == "unavailable"
    zha_entry.mock_state(hass, ConfigEntryState.LOADED)
    await hass.async_block_till_done()
    assert hass.states.get(ACTIVITY_ENTITY_ID).state == "Kari unlocked with code"
    await hass.config_entries.async_reload(lock.entry.entry_id)
    await hass.async_block_till_done()

    # The integration never writes unknown over an activity, so by hand.
    hass.states.async_set(ACTIVITY_ENTITY_ID, "unknown")
    await hass.async_block_till_done()
    hass.states.async_remove(ACTIVITY_ENTITY_ID)
    await hass.async_block_till_done()

    assert _messages(calls) == []


async def test_a_changed_attribute_that_is_no_event_is_silent(hass: HomeAssistant, lock, tmp_path) -> None:
    """Renaming the sensor writes its state again with the same activity."""
    calls = async_mock_service(hass, "notify", "phone")
    lock.report(KARI_UNLOCKS)
    await hass.async_block_till_done()
    await _automation(hass, tmp_path)

    state = hass.states.get(ACTIVITY_ENTITY_ID)
    hass.states.async_set(ACTIVITY_ENTITY_ID, state.state, {**state.attributes, "friendly_name": "Front door"})
    await hass.async_block_till_done()

    assert _messages(calls) == []


@pytest.mark.parametrize(("only_unlock", "expected"), [(True, []), (False, ["Kari locked via keypad"])])
async def test_unlock_only_decides_about_locking(
    hass: HomeAssistant, lock, tmp_path, only_unlock: bool, expected: list[str]
) -> None:
    """Auto-lock stays out of it either way, as it does on the sensor."""
    calls = async_mock_service(hass, "notify", "phone")
    await _automation(hass, tmp_path, only_unlock=only_unlock)

    lock.report(KARI_LOCKS)
    lock.report(AUTO_LOCK)
    await hass.async_block_till_done()

    assert _messages(calls) == expected
