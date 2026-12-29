"""The two unlock notification blueprints, run by Home Assistant's own automation.

The events go in at the lock's cluster and the notifications come out at the
notify action, so the trigger, the conditions and the texts are tried against
the activity sensor as it really behaves. Both blueprints go through the same
scenarios, so that a fix in one cannot miss the other.
"""

from __future__ import annotations

import asyncio
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
import voluptuous as vol
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import template
from homeassistant.setup import async_setup_component

from custom_components.onesti_lock.const import CONF_IEEE, CONF_MODEL, DOMAIN
from custom_components.onesti_lock.events import ATTR_OPERATION_EVENT
from tests_ha.conftest import DEVICE_SLUG, LOCK_IEEE, LOCK_MODEL, lock_cluster
from tests_ha.plugin import (
    MockConfigEntry,
    MockModule,
    async_mock_service,
    mock_integration,
    mock_platform,
)

BLUEPRINTS = Path(__file__).resolve().parents[1] / "blueprints/automation"
ACTIVITY_ENTITY_ID = f"sensor.{DEVICE_SLUG}_last_activity"
AUTOMATION_ENTITY_ID = "automation.unlock"

KARI_UNLOCKS = 0x02020005  # keypad, unlock, slot 5
OLA_UNLOCKS = 0x03020006  # fingerprint, unlock, slot 6
SLOT_7_UNLOCKS = 0x02020007  # keypad, unlock, a slot without a name
ZIGBEE_UNLOCKS = 0x00020000  # zigbee, unlock, no user
KARI_LOCKS = 0x02010005  # keypad, lock, slot 5
AUTO_LOCK = 0x0A010000  # auto, lock, no user


@dataclass(frozen=True)
class Notifier:
    """One of the blueprints, and what sets its notifications apart."""

    file: str
    unlocked_title: str
    locked_title: str
    shows_time: bool
    inputs: Callable[[HomeAssistant], dict[str, str]]

    def message(self, text: str, time: str) -> str:
        return f"{text} @ {time}" if self.shows_time else text


def _phone(hass: HomeAssistant) -> str:
    """A phone in a stand-in for mobile_app, which sends to notify.phone.

    The real mobile_app does not import here, as it wants packages the test
    plugins do not install. The schema and the rendering are the ones in its
    device_action.py, the same in both pinned releases.
    """

    async def _notify(hass: HomeAssistant, config: dict, variables: dict, context) -> None:
        data = {key: template.render_complex(config[key], variables) for key in ("message", "title") if key in config}
        await hass.services.async_call("notify", "phone", data, blocking=True, context=context)

    mock_integration(hass, MockModule("mobile_app"))
    mock_platform(
        hass,
        "mobile_app.device_action",
        SimpleNamespace(
            ACTION_SCHEMA=cv.DEVICE_ACTION_BASE_SCHEMA.extend(
                {
                    vol.Required("type"): "notify",
                    vol.Required("message"): cv.template,
                    vol.Optional("title"): cv.template,
                    vol.Optional("data"): cv.template_complex,
                }
            ),
            async_call_action_from_config=_notify,
        ),
    )
    entry = MockConfigEntry(domain="mobile_app", state=ConfigEntryState.LOADED)
    entry.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={("mobile_app", "phone")}, name="Phone"
    )
    return device.id


@pytest.fixture(
    params=[
        pytest.param(
            Notifier(
                file="unlock_activity_notify.yaml",
                unlocked_title="Door lock: unlock",
                locked_title="Door lock: lock",
                shows_time=False,
                inputs=lambda hass: {"notify_service": "notify.phone"},
            ),
            id="any_service",
        ),
        pytest.param(
            Notifier(
                file="unlock_phone_notify.yaml",
                unlocked_title="Door unlocked",
                locked_title="Door locked",
                shows_time=True,
                inputs=lambda hass: {"phone": _phone(hass)},
            ),
            id="phone",
        ),
    ]
)
def notifier(request) -> Notifier:
    return request.param


@pytest.fixture
def zha_entry(hass: HomeAssistant, mock_zha) -> MockConfigEntry:
    entry = MockConfigEntry(domain="zha", state=ConfigEntryState.LOADED)
    entry.add_to_hass(hass)
    return entry


@pytest.fixture
async def lock(hass: HomeAssistant, mock_zha, zha_entry, freezer) -> SimpleNamespace:
    """A lock that has reported once, since a first report is not notified.

    That report comes at 14:30 local time, and each later one a minute after
    the one before, so the first in a test is at 14:31.
    """
    await hass.config.async_set_time_zone("Europe/Oslo")
    freezer.move_to("2026-01-15 13:29:00+00:00")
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
        freezer.tick(timedelta(minutes=1))
        lock_cluster(mock_zha).deliver(ATTR_OPERATION_EVENT, value)

    report(KARI_LOCKS)
    await hass.async_block_till_done()
    return SimpleNamespace(entry=entry, report=report)


async def _automation(hass: HomeAssistant, tmp_path: Path, notifier: Notifier, **inputs) -> None:
    """An automation from the blueprint file, imported as a user has it."""
    folder = tmp_path / "blueprints/automation/onesti_lock"
    folder.mkdir(parents=True)
    shutil.copy(BLUEPRINTS / notifier.file, folder / notifier.file)
    hass.config.config_dir = str(tmp_path)
    config = {
        "alias": "unlock",
        "use_blueprint": {
            "path": f"onesti_lock/{notifier.file}",
            "input": {"activity_sensor": ACTIVITY_ENTITY_ID, **notifier.inputs(hass), **inputs},
        },
    }
    assert await async_setup_component(hass, "automation", {"automation": [config]})
    await hass.async_block_till_done()
    assert hass.states.get(AUTOMATION_ENTITY_ID).state == "on"


def _sent(calls: list[ServiceCall]) -> list[tuple[str, str]]:
    return [(call.data["title"], call.data["message"]) for call in calls]


async def test_the_same_person_twice_gives_two_notifications(
    hass: HomeAssistant, lock, tmp_path, notifier: Notifier
) -> None:
    """The second one with its own time, though the sensor's state is the same."""
    calls = async_mock_service(hass, "notify", "phone")
    await _automation(hass, tmp_path, notifier)

    for _ in range(2):
        lock.report(KARI_UNLOCKS)
        await hass.async_block_till_done()

    assert _sent(calls) == [
        (notifier.unlocked_title, notifier.message("Kari unlocked via keypad", "14:31")),
        (notifier.unlocked_title, notifier.message("Kari unlocked via keypad", "14:32")),
    ]


async def test_an_unlock_during_a_slow_notification_is_not_lost(
    hass: HomeAssistant, lock, tmp_path, notifier: Notifier
) -> None:
    """Each run also names the person it was started for, not the latest."""
    sent: list[str] = []
    sending = asyncio.Event()
    release = asyncio.Event()

    async def _slow(call: ServiceCall) -> None:
        sending.set()
        await release.wait()
        sent.append(call.data["message"])

    hass.services.async_register("notify", "phone", _slow)
    await _automation(hass, tmp_path, notifier)

    lock.report(KARI_UNLOCKS)
    await sending.wait()
    lock.report(OLA_UNLOCKS)
    lock.report(KARI_UNLOCKS)
    release.set()
    await hass.async_block_till_done()

    assert sent == [
        notifier.message("Kari unlocked via keypad", "14:31"),
        notifier.message("Ola unlocked via fingerprint", "14:32"),
        notifier.message("Kari unlocked via keypad", "14:33"),
    ]


@pytest.mark.parametrize("only_unlock", [True, False])
async def test_a_sensor_going_away_and_back_is_silent(
    hass: HomeAssistant, lock, zha_entry: MockConfigEntry, tmp_path, notifier: Notifier, only_unlock: bool
) -> None:
    calls = async_mock_service(hass, "notify", "phone")
    lock.report(KARI_UNLOCKS)
    await hass.async_block_till_done()
    await _automation(hass, tmp_path, notifier, only_unlock=only_unlock)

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

    assert _sent(calls) == []


async def test_a_changed_attribute_that_is_no_event_is_silent(
    hass: HomeAssistant, lock, tmp_path, notifier: Notifier
) -> None:
    """Renaming the sensor writes its state again with the same activity."""
    calls = async_mock_service(hass, "notify", "phone")
    lock.report(KARI_UNLOCKS)
    await hass.async_block_till_done()
    await _automation(hass, tmp_path, notifier)

    state = hass.states.get(ACTIVITY_ENTITY_ID)
    hass.states.async_set(ACTIVITY_ENTITY_ID, state.state, {**state.attributes, "friendly_name": "Front door"})
    await hass.async_block_till_done()

    assert _sent(calls) == []


@pytest.mark.parametrize("only_unlock", [True, False])
async def test_unlock_only_decides_about_locking(
    hass: HomeAssistant, lock, tmp_path, notifier: Notifier, only_unlock: bool
) -> None:
    """Auto-lock stays out of it either way, as it does on the sensor."""
    calls = async_mock_service(hass, "notify", "phone")
    await _automation(hass, tmp_path, notifier, only_unlock=only_unlock)

    lock.report(KARI_LOCKS)
    lock.report(AUTO_LOCK)
    await hass.async_block_till_done()

    locked = (notifier.locked_title, notifier.message("Kari locked via keypad", "14:31"))
    assert _sent(calls) == ([] if only_unlock else [locked])


@pytest.mark.parametrize(
    ("value", "text"),
    [
        pytest.param(SLOT_7_UNLOCKS, "Slot 7 unlocked via keypad", id="unnamed_slot"),
        pytest.param(ZIGBEE_UNLOCKS, "Unknown unlocked via zigbee", id="no_user"),
    ],
)
async def test_an_unlock_without_a_name_is_still_notified(
    hass: HomeAssistant, lock, tmp_path, notifier: Notifier, value: int, text: str
) -> None:
    calls = async_mock_service(hass, "notify", "phone")
    await _automation(hass, tmp_path, notifier)

    lock.report(value)
    await hass.async_block_till_done()

    assert _sent(calls) == [(notifier.unlocked_title, notifier.message(text, "14:31"))]
