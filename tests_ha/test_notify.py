"""The built-in unlock notification on a real Home Assistant.

A report goes in at the lock's cluster and the message comes out at Home
Assistant's own notify component: real notify entities through
notify.send_message, and actions registered with the schema the old notify
platforms use. The settings are written straight into the entry options.

mobile_app does not import here, as it wants packages the test plugins do
not install, so its own entity and action are stood in for by these two.

The tests of silence end with an unlock that is notified, so that none of
them passes because nothing is ever sent.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import pytest
from homeassistant.components.notify import NOTIFY_SERVICE_SCHEMA, NotifyEntity, NotifyEntityFeature
from homeassistant.config_entries import ConfigEntryDisabler, ConfigEntryState
from homeassistant.const import EVENT_HOMEASSISTANT_STARTED
from homeassistant.core import CoreState, HomeAssistant, ServiceCall, State
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.translation import async_get_translations
from homeassistant.setup import async_setup_component

from custom_components.onesti_lock import notifier
from custom_components.onesti_lock.const import (
    CMD_SET_PIN,
    CONF_IEEE,
    CONF_MODEL,
    CONF_NOTIFY,
    CONF_NOTIFY_ENTITIES,
    CONF_NOTIFY_LEVEL,
    CONF_NOTIFY_SERVICES,
    CONF_NOTIFY_SLOTS,
    DOMAIN,
    NOTIFY_LEVEL_ALL,
    NOTIFY_LEVEL_CREDENTIAL,
    NOTIFY_LEVEL_UNLOCK,
)
from custom_components.onesti_lock.events import ATTR_OPERATION_EVENT
from tests_ha.conftest import (
    DEVICE_SLUG,
    LISTENER_PATHS,
    LOCK_IEEE,
    LOCK_MODEL,
    FakeDoorLockCluster,
    lock_cluster,
    make_lock_proxy,
)
from tests_ha.plugin import (
    MockConfigEntry,
    async_capture_events,
    mock_restore_cache_with_extra_data,
)

ACTIVITY_ENTITY_ID = f"sensor.{DEVICE_SLUG}_last_activity"
LOCK_NAME = "NimlyPRO (3344)"
SECOND_IEEE = "00:0d:6f:00:55:66:77:88"

# attrid 0x0100 payloads: source byte, action byte, user slot (uint16).
KARI_UNLOCKS = 0x02020005  # keypad, unlock, slot 5
KARI_LOCKS = 0x02010005  # keypad, lock, slot 5
ZIGBEE_UNLOCKS = 0x00020000  # zigbee, unlock, no user
ZIGBEE_LOCKS = 0x00010000  # zigbee, lock, no user
UNATTRIBUTED_UNLOCK = 0x05020000  # Code Pro, unlock, no user
CODE_PRO_RELOCK = 0x05010000  # Code Pro, lock, no user
AUTO_LOCK = 0x0A010000  # auto, lock, no user

PHONE = "notify.karis_phone"
TABLET = "notify.hall_tablet"
ACTION = "notify.mobile_app_karis_phone"

KARI = {"title": LOCK_NAME, "message": "Kari unlocked with code"}


class Channel:
    """What a channel was sent, and how it behaves when it is."""

    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []
        self.error: Exception | None = None
        self.gate: asyncio.Event | None = None

    async def receive(self, **data: Any) -> None:
        if self.gate is not None:
            await self.gate.wait()
        if self.error is not None:
            raise self.error
        self.sent.append(data)


class ChannelEntity(NotifyEntity):
    """A notify entity that hands everything on to a Channel."""

    def __init__(self, entity_id: str, channel: Channel, features: NotifyEntityFeature) -> None:
        self.entity_id = entity_id
        self._attr_name = entity_id
        self._attr_supported_features = features
        self._channel = channel

    async def async_send_message(self, message: str, title: str | None = None) -> None:
        await self._channel.receive(message=message, **({} if title is None else {"title": title}))


async def _entity(hass: HomeAssistant, entity_id: str, *, title: bool = True) -> Channel:
    channel = Channel()
    assert await async_setup_component(hass, "notify", {})
    features = NotifyEntityFeature.TITLE if title else NotifyEntityFeature(0)
    await hass.data["notify"].async_add_entities([ChannelEntity(entity_id, channel, features)])
    return channel


def _action(hass: HomeAssistant, action: str) -> Channel:
    channel = Channel()

    async def _handle(call: ServiceCall) -> None:
        await channel.receive(**call.data)

    hass.services.async_register(*action.split("."), _handle, schema=NOTIFY_SERVICE_SCHEMA)
    return channel


def _settings(*entities: str, actions: tuple[str, ...] = (), level: str = NOTIFY_LEVEL_UNLOCK) -> dict:
    return {
        CONF_NOTIFY_ENTITIES: list(entities),
        CONF_NOTIFY_SERVICES: list(actions),
        CONF_NOTIFY_LEVEL: level,
    }


def _add_entry(hass: HomeAssistant, notify: dict | None) -> MockConfigEntry:
    options: dict[str, Any] = {"slots": {"5": {"name": "Kari", "has_pin": True}}}
    if notify is not None:
        options[CONF_NOTIFY] = notify
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=2,
        minor_version=3,
        unique_id=LOCK_IEEE,
        title="Onesti Lock (11:22:33:44)",
        data={CONF_IEEE: LOCK_IEEE, CONF_MODEL: LOCK_MODEL},
        options=options,
    )
    entry.add_to_hass(hass)
    return entry


async def _setup(hass: HomeAssistant, notify: dict | None) -> MockConfigEntry:
    entry = _add_entry(hass, notify)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    return entry


async def _report(hass: HomeAssistant, mock_zha, *values: int) -> None:
    for value in values:
        lock_cluster(mock_zha).deliver(ATTR_OPERATION_EVENT, value)
        await hass.async_block_till_done(wait_background_tasks=True)


async def _let_run() -> None:
    """Run what can run, with a channel still hanging.

    async_block_till_done would wait for it: Home Assistant tracks the call
    into an entity as a task of its own.
    """
    for _ in range(20):
        await asyncio.sleep(0)


def _issue(hass: HomeAssistant, entry: MockConfigEntry) -> ir.IssueEntry | None:
    return ir.async_get(hass).async_get_issue(DOMAIN, f"notify_channel_missing_{entry.entry_id}")


def _warnings(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [
        record.getMessage()
        for record in caplog.records
        if record.name == notifier.__name__ and record.levelno >= logging.WARNING
    ]


@pytest.fixture
def zha_entry(hass: HomeAssistant, mock_zha) -> MockConfigEntry:
    entry = MockConfigEntry(domain="zha", state=ConfigEntryState.LOADED)
    entry.add_to_hass(hass)
    return entry


# -- What is sent, and where --


@pytest.mark.parametrize("notify", [None, _settings()], ids=["never_set", "no_channels"])
async def test_off_until_a_channel_is_chosen(hass: HomeAssistant, mock_zha, notify: dict | None) -> None:
    phone = await _entity(hass, PHONE)
    calls = async_capture_events(hass, "call_service")
    entry = await _setup(hass, notify)

    await _report(hass, mock_zha, KARI_UNLOCKS)

    assert calls == []
    assert _issue(hass, entry) is None

    hass.config_entries.async_update_entry(entry, options={**entry.options, CONF_NOTIFY: _settings(PHONE)})
    await _report(hass, mock_zha, KARI_UNLOCKS)
    assert phone.sent == [KARI]


@pytest.mark.parametrize("cluster_class", LISTENER_PATHS, indirect=True)
@pytest.mark.parametrize(
    ("language", "message"), [("en", "Kari unlocked with code"), ("nb", "Kari låste opp med kode")]
)
async def test_an_entity_gets_the_lock_as_title(
    hass: HomeAssistant, mock_zha, language: str, message: str
) -> None:
    hass.config.language = language
    phone = await _entity(hass, PHONE)
    await _setup(hass, _settings(PHONE))

    await _report(hass, mock_zha, KARI_UNLOCKS)

    assert phone.sent == [{"title": LOCK_NAME, "message": message}]


async def test_the_name_the_user_gave_the_lock_wins(hass: HomeAssistant, mock_zha) -> None:
    phone = await _entity(hass, PHONE)
    entry = await _setup(hass, _settings(PHONE))
    registry = dr.async_get(hass)
    (device,) = dr.async_entries_for_config_entry(registry, entry.entry_id)
    registry.async_update_device(device.id, name_by_user="Front door")

    await _report(hass, mock_zha, KARI_UNLOCKS)

    assert phone.sent == [{"title": "Front door", "message": "Kari unlocked with code"}]


async def test_an_entity_without_titles_gets_the_lock_in_the_message(hass: HomeAssistant, mock_zha) -> None:
    tablet = await _entity(hass, TABLET, title=False)
    await _setup(hass, _settings(TABLET))

    await _report(hass, mock_zha, KARI_UNLOCKS)

    assert tablet.sent == [{"message": f"{LOCK_NAME}: Kari unlocked with code"}]


def test_the_title_feature_is_home_assistants_own() -> None:
    assert NotifyEntityFeature.TITLE == notifier.FEATURE_TITLE


async def test_an_action_gets_title_and_message(hass: HomeAssistant, mock_zha) -> None:
    action = _action(hass, ACTION)
    await _setup(hass, _settings(actions=(ACTION,)))

    await _report(hass, mock_zha, KARI_UNLOCKS)

    assert action.sent == [KARI]


async def test_every_channel_gets_one(hass: HomeAssistant, mock_zha) -> None:
    phone = await _entity(hass, PHONE)
    # The same name as an entity and as an action is two channels.
    action = _action(hass, PHONE)
    tablet = await _entity(hass, TABLET, title=False)
    await _setup(hass, _settings(PHONE, TABLET, actions=(PHONE,)))

    await _report(hass, mock_zha, KARI_UNLOCKS)

    assert [len(channel.sent) for channel in (phone, action, tablet)] == [1, 1, 1]


async def test_only_the_chosen_user_is_notified_about(hass: HomeAssistant, mock_zha) -> None:
    phone = await _entity(hass, PHONE)
    await _setup(hass, {**_settings(PHONE), CONF_NOTIFY_SLOTS: [5]})

    await _report(hass, mock_zha, 0x02020004, ZIGBEE_UNLOCKS, KARI_UNLOCKS)

    assert phone.sent == [KARI]


async def test_the_same_person_twice_is_two_notifications(hass: HomeAssistant, mock_zha) -> None:
    phone = await _entity(hass, PHONE)
    await _setup(hass, _settings(PHONE))

    await _report(hass, mock_zha, KARI_UNLOCKS, KARI_UNLOCKS)

    assert phone.sent == [KARI, KARI]


@pytest.mark.parametrize(
    ("level", "expected"),
    [
        (NOTIFY_LEVEL_CREDENTIAL, ["Kari unlocked with code"]),
        (NOTIFY_LEVEL_UNLOCK, ["Kari unlocked with code", "Unlocked via Zigbee", "Unlocked"]),
        (
            NOTIFY_LEVEL_ALL,
            [
                "Kari unlocked with code",
                "Unlocked via Zigbee",
                "Unlocked",
                "Kari locked with code",
                "Locked via Zigbee",
            ],
        ),
    ],
)
async def test_the_level_decides_what_is_notified(
    hass: HomeAssistant, mock_zha, level: str, expected: list[str]
) -> None:
    phone = await _entity(hass, PHONE)
    await _setup(hass, _settings(PHONE, level=level))

    await _report(
        hass,
        mock_zha,
        KARI_UNLOCKS,
        ZIGBEE_UNLOCKS,
        UNATTRIBUTED_UNLOCK,
        KARI_LOCKS,
        ZIGBEE_LOCKS,
        AUTO_LOCK,
        CODE_PRO_RELOCK,
    )

    assert [sent["message"] for sent in phone.sent] == expected


async def test_the_echo_of_our_own_wake_is_not_notified(hass: HomeAssistant, mock_zha) -> None:
    """The lock does not answer, is woken by locking it, and reports that."""
    phone = await _entity(hass, PHONE)
    entry = await _setup(hass, _settings(PHONE, level=NOTIFY_LEVEL_ALL))
    zha = MockConfigEntry(domain="zha")
    zha.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=zha.entry_id,
        connections={(dr.CONNECTION_ZIGBEE, LOCK_IEEE)},
        identifiers={("zha", LOCK_IEEE)},
    )
    er.async_get(hass).async_get_or_create("lock", "zha", LOCK_IEEE, device_id=device.id, config_entry=zha)

    async def _lock(call: ServiceCall) -> None:
        lock_cluster(mock_zha).deliver(ATTR_OPERATION_EVENT, ZIGBEE_LOCKS)

    hass.services.async_register("lock", "lock", _lock)
    lock_cluster(mock_zha).command_effects[:] = [TimeoutError()]
    outcome = await entry.runtime_data.set_pin(5, "Kari", "2580")
    await hass.async_block_till_done(wait_background_tasks=True)

    assert outcome.delivered
    assert [sent["command"] for sent in lock_cluster(mock_zha).commands] == [CMD_SET_PIN] * 2
    assert phone.sent == []

    await _report(hass, mock_zha, KARI_UNLOCKS)
    assert phone.sent == [KARI]


async def test_a_disabled_activity_sensor_changes_nothing(hass: HomeAssistant, mock_zha) -> None:
    phone = await _entity(hass, PHONE)
    entry = _add_entry(hass, _settings(PHONE))
    er.async_get(hass).async_get_or_create(
        "sensor",
        DOMAIN,
        f"{entry.entry_id}-activity",
        config_entry=entry,
        disabled_by=er.RegistryEntryDisabler.USER,
        suggested_object_id=f"{DEVICE_SLUG}_last_activity",
    )
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.states.get(ACTIVITY_ENTITY_ID) is None

    await _report(hass, mock_zha, KARI_UNLOCKS)

    assert phone.sent == [KARI]


# -- Slow and broken channels --


async def test_a_hanging_channel_holds_up_nothing(hass: HomeAssistant, mock_zha) -> None:
    phone = await _entity(hass, PHONE)
    phone.gate = asyncio.Event()
    action = _action(hass, ACTION)
    await _setup(hass, _settings(PHONE, actions=(ACTION,)))
    events = async_capture_events(hass, "onesti_lock_activity")

    lock_cluster(mock_zha).deliver(ATTR_OPERATION_EVENT, KARI_UNLOCKS)
    await _let_run()

    assert phone.sent == []
    assert hass.states.get(ACTIVITY_ENTITY_ID).state == "Kari unlocked with code"
    assert len(events) == 1
    assert action.sent == [KARI]

    # Nor does it hold up the next one.
    lock_cluster(mock_zha).deliver(ATTR_OPERATION_EVENT, ZIGBEE_UNLOCKS)
    await _let_run()
    assert [sent["message"] for sent in action.sent] == ["Kari unlocked with code", "Unlocked via Zigbee"]

    phone.gate.set()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert len(phone.sent) == 2


async def test_the_sensor_and_the_event_come_first(hass: HomeAssistant, mock_zha) -> None:
    """Even a channel that answers at once is called after both."""
    seen: list[tuple[str, int]] = []
    events = async_capture_events(hass, "onesti_lock_activity")

    async def _handle(call: ServiceCall) -> None:
        seen.append((hass.states.get(ACTIVITY_ENTITY_ID).state, len(events)))

    hass.services.async_register(*ACTION.split("."), _handle)
    await _setup(hass, _settings(actions=(ACTION,)))

    await _report(hass, mock_zha, KARI_UNLOCKS)

    assert seen == [("Kari unlocked with code", 1)]


async def test_a_reload_does_not_cancel_a_notification(hass: HomeAssistant, mock_zha) -> None:
    phone = await _entity(hass, PHONE)
    phone.gate = asyncio.Event()
    entry = await _setup(hass, _settings(PHONE))
    lock_cluster(mock_zha).deliver(ATTR_OPERATION_EVENT, KARI_UNLOCKS)
    await _let_run()

    assert await hass.config_entries.async_reload(entry.entry_id)
    phone.gate.set()
    await hass.async_block_till_done(wait_background_tasks=True)

    assert phone.sent == [KARI]


async def test_a_failing_channel_is_logged_once_until_it_works(
    hass: HomeAssistant, mock_zha, caplog: pytest.LogCaptureFixture
) -> None:
    phone = await _entity(hass, PHONE)
    phone.error = HomeAssistantError("push to token abc123 failed")
    action = _action(hass, ACTION)
    entry = await _setup(hass, _settings(PHONE, actions=(ACTION,)))

    await _report(hass, mock_zha, KARI_UNLOCKS, KARI_UNLOCKS)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await _report(hass, mock_zha, KARI_UNLOCKS)

    (warning,) = _warnings(caplog)
    assert PHONE in warning
    assert "HomeAssistantError" in warning
    # The text of someone else's error is not ours to repeat.
    assert "abc123" not in warning
    assert len(action.sent) == 3
    # A phone that is off is not something to repair.
    assert _issue(hass, entry) is None

    phone.error = None
    await _report(hass, mock_zha, KARI_UNLOCKS)
    assert phone.sent == [KARI]
    phone.error = HomeAssistantError("again")
    await _report(hass, mock_zha, KARI_UNLOCKS)
    assert len(_warnings(caplog)) == 2


async def test_a_channel_that_never_answers_is_given_up_on(
    hass: HomeAssistant, mock_zha, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(notifier, "SEND_TIMEOUT_S", 0.01)
    phone = await _entity(hass, PHONE)
    phone.gate = asyncio.Event()
    await _setup(hass, _settings(PHONE))

    await _report(hass, mock_zha, KARI_UNLOCKS)

    (warning,) = _warnings(caplog)
    assert "TimeoutError" in warning


async def test_an_unavailable_entity_is_a_failure(
    hass: HomeAssistant, mock_zha, caplog: pytest.LogCaptureFixture
) -> None:
    """Home Assistant skips it without an error, so nothing else would say so."""
    phone = await _entity(hass, PHONE)
    hass.states.async_set(PHONE, "unavailable")
    entry = await _setup(hass, _settings(PHONE))

    await _report(hass, mock_zha, KARI_UNLOCKS, KARI_UNLOCKS)

    (warning,) = _warnings(caplog)
    assert "unavailable" in warning
    assert phone.sent == []
    assert _issue(hass, entry) is None


async def test_an_error_before_sending_stays_out_of_the_listener(
    hass: HomeAssistant, mock_zha, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _entity(hass, PHONE)
    await _setup(hass, _settings(PHONE))

    def _broken(*args: Any) -> str:
        raise RuntimeError("broken")

    monkeypatch.setattr(notifier, "format_activity", _broken)
    # Raises here if the notifier lets it through.
    await _report(hass, mock_zha, KARI_UNLOCKS)

    (error,) = _warnings(caplog)
    assert "Could not start the notifications" in error


# -- Channels that are gone --


@pytest.mark.parametrize("kind", ["entity", "action"])
async def test_a_missing_channel_is_a_repair_issue_until_it_is_back(
    hass: HomeAssistant, mock_zha, kind: str
) -> None:
    tablet = await _entity(hass, TABLET)
    gone = _settings(TABLET, PHONE) if kind == "entity" else _settings(TABLET, actions=(ACTION,))
    name = PHONE if kind == "entity" else ACTION
    entry = await _setup(hass, gone)

    # Found at startup, before anyone has unlocked anything.
    issue = _issue(hass, entry)
    assert issue is not None
    assert issue.severity is ir.IssueSeverity.WARNING
    assert issue.is_fixable is False
    # A persistent one puts its placeholders in Home Assistant's diagnostics.
    assert issue.is_persistent is False
    assert issue.translation_placeholders == {"lock": LOCK_NAME, "channels": name}

    await _report(hass, mock_zha, KARI_UNLOCKS)
    assert tablet.sent == [KARI]
    assert _issue(hass, entry) is not None

    back = await _entity(hass, PHONE) if kind == "entity" else _action(hass, ACTION)
    await _report(hass, mock_zha, KARI_UNLOCKS)
    assert back.sent == [KARI]
    assert _issue(hass, entry) is None


@pytest.mark.parametrize("kind", ["entity", "action"])
async def test_the_issue_goes_when_the_channel_comes_back(hass: HomeAssistant, mock_zha, kind: str) -> None:
    """Without anyone touching the lock, and with nothing left listening."""
    listening = dict(hass.bus.async_listeners())
    entry = await _setup(hass, _settings(PHONE) if kind == "entity" else _settings(actions=(ACTION,)))
    assert _issue(hass, entry) is not None
    assert entry in notifier._WATCHES

    # Someone else's channel changes nothing.
    await _entity(hass, TABLET)
    _action(hass, "notify.family")
    await hass.async_block_till_done()
    assert _issue(hass, entry) is not None

    await _entity(hass, PHONE) if kind == "entity" else _action(hass, ACTION)
    await hass.async_block_till_done()
    assert _issue(hass, entry) is None
    assert entry not in notifier._WATCHES
    assert hass.bus.async_listeners().get("service_registered") == listening.get("service_registered")


async def test_the_issue_names_what_is_still_missing(hass: HomeAssistant, mock_zha) -> None:
    entry = await _setup(hass, _settings(PHONE, actions=(ACTION,)))
    assert _issue(hass, entry).translation_placeholders["channels"] == f"{PHONE}, {ACTION}"

    await _entity(hass, PHONE)
    await hass.async_block_till_done()
    assert _issue(hass, entry).translation_placeholders["channels"] == ACTION

    _action(hass, ACTION)
    await hass.async_block_till_done()
    assert _issue(hass, entry) is None


async def test_nothing_listens_without_an_issue(hass: HomeAssistant, mock_zha) -> None:
    await _entity(hass, PHONE)
    entry = await _setup(hass, _settings(PHONE))
    assert entry not in notifier._WATCHES

    assert await hass.config_entries.async_unload(entry.entry_id)
    hass.config_entries.async_update_entry(entry, options={**entry.options, CONF_NOTIFY: _settings(TABLET)})
    assert await hass.config_entries.async_setup(entry.entry_id)
    assert entry in notifier._WATCHES

    # An unloaded lock keeps the issue, for the sake of Ignore, but not the listener.
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert _issue(hass, entry) is not None
    assert entry not in notifier._WATCHES


async def test_a_channel_that_goes_away_is_found_at_the_next_unlock(hass: HomeAssistant, mock_zha) -> None:
    _action(hass, ACTION)
    entry = await _setup(hass, _settings(actions=(ACTION,)))
    assert _issue(hass, entry) is None

    hass.services.async_remove(*ACTION.split("."))
    await _report(hass, mock_zha, KARI_UNLOCKS)

    assert _issue(hass, entry) is not None


@pytest.mark.parametrize("comes_up", [True, False])
async def test_channels_are_checked_when_home_assistant_has_started(
    hass: HomeAssistant, mock_zha, comes_up: bool
) -> None:
    """Notify actions are registered along the way, so not a moment earlier."""
    hass.set_state(CoreState.starting)
    entry = await _setup(hass, _settings(actions=(ACTION,)))
    assert _issue(hass, entry) is None

    if comes_up:
        _action(hass, ACTION)
    hass.set_state(CoreState.running)
    hass.bus.async_fire(EVENT_HOMEASSISTANT_STARTED)
    await hass.async_block_till_done()

    assert (_issue(hass, entry) is None) is comes_up


async def _started(hass: HomeAssistant) -> None:
    hass.set_state(CoreState.running)
    hass.bus.async_fire(EVENT_HOMEASSISTANT_STARTED)
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_a_channel_that_is_not_ready_is_waited_for_during_startup(
    hass: HomeAssistant, mock_zha, freezer, caplog: pytest.LogCaptureFixture
) -> None:
    """The ready channel gets it at once, the other one once, with the time of the event."""
    await hass.config.async_set_time_zone("Europe/Oslo")
    freezer.move_to("2026-12-29 13:32:00+00:00")
    hass.set_state(CoreState.starting)
    tablet = await _entity(hass, TABLET)
    entry = await _setup(hass, _settings(TABLET, PHONE, actions=(ACTION,)))

    await _report(hass, mock_zha, KARI_UNLOCKS)
    assert tablet.sent == [KARI]
    assert _issue(hass, entry) is None

    phone = await _entity(hass, PHONE)
    action = _action(hass, ACTION)
    freezer.move_to("2026-12-29 13:35:00+00:00")
    await _started(hass)
    late = {"title": LOCK_NAME, "message": "Kari unlocked with code at 14:32"}
    assert (phone.sent, action.sent, tablet.sent) == ([late], [late], [KARI])

    await _report(hass, mock_zha, KARI_UNLOCKS)
    assert (phone.sent, action.sent, tablet.sent) == ([late, KARI], [late, KARI], [KARI, KARI])
    assert _warnings(caplog) == []


async def test_an_entity_still_unavailable_during_startup_is_waited_for(hass: HomeAssistant, mock_zha) -> None:
    """Home Assistant shows a registered entity as unavailable until its integration has loaded."""
    hass.set_state(CoreState.starting)
    phone = await _entity(hass, PHONE)
    state = hass.states.get(PHONE)
    await _setup(hass, _settings(PHONE))
    hass.states.async_set(PHONE, "unavailable", state.attributes)

    await _report(hass, mock_zha, KARI_UNLOCKS)
    assert phone.sent == []

    hass.states.async_set(PHONE, state.state, state.attributes)
    await _started(hass)
    assert len(phone.sent) == 1


async def test_a_held_notification_survives_a_reload_during_startup(hass: HomeAssistant, mock_zha) -> None:
    hass.set_state(CoreState.starting)
    entry = await _setup(hass, _settings(PHONE))
    await _report(hass, mock_zha, KARI_UNLOCKS)

    assert await hass.config_entries.async_reload(entry.entry_id)
    phone = await _entity(hass, PHONE)
    await _started(hass)
    assert len(phone.sent) == 1


async def test_an_entry_turned_off_during_startup_sends_nothing(hass: HomeAssistant, mock_zha) -> None:
    hass.set_state(CoreState.starting)
    entry = await _setup(hass, _settings(PHONE))
    await _report(hass, mock_zha, KARI_UNLOCKS)
    await hass.config_entries.async_set_disabled_by(entry.entry_id, ConfigEntryDisabler.USER)

    phone = await _entity(hass, PHONE)
    await _started(hass)
    await hass.config_entries.async_set_disabled_by(entry.entry_id, None)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert phone.sent == []

    await _report(hass, mock_zha, KARI_UNLOCKS)
    assert phone.sent == [KARI]


async def test_a_channel_dropped_during_startup_gets_nothing(hass: HomeAssistant, mock_zha) -> None:
    hass.set_state(CoreState.starting)
    entry = await _setup(hass, _settings(PHONE, TABLET))
    await _report(hass, mock_zha, KARI_UNLOCKS)
    hass.config_entries.async_update_entry(entry, options={**entry.options, CONF_NOTIFY: _settings(TABLET)})

    phone, tablet = await _entity(hass, PHONE), await _entity(hass, TABLET)
    await _started(hass)
    assert (len(phone.sent), len(tablet.sent)) == (0, 1)


async def test_a_channel_missing_after_startup_is_logged_once(
    hass: HomeAssistant, mock_zha, caplog: pytest.LogCaptureFixture
) -> None:
    """Held or not, a lost notification leaves one line, and it says nothing about who."""
    hass.set_state(CoreState.starting)
    entry = await _setup(hass, _settings(actions=(ACTION,)))
    await _report(hass, mock_zha, KARI_UNLOCKS, KARI_UNLOCKS)
    assert _warnings(caplog) == []

    await _started(hass)
    (warning,) = _warnings(caplog)
    assert ACTION in warning
    assert "Kari" not in warning
    assert "unlocked" not in warning
    assert _issue(hass, entry) is not None

    await _report(hass, mock_zha, KARI_UNLOCKS)
    assert len(_warnings(caplog)) == 1

    action = _action(hass, ACTION)
    await _report(hass, mock_zha, KARI_UNLOCKS)
    assert action.sent == [KARI]
    hass.services.async_remove("notify", ACTION.removeprefix("notify."))
    await _report(hass, mock_zha, KARI_UNLOCKS)
    assert len(_warnings(caplog)) == 2


async def test_only_so_many_are_held(
    hass: HomeAssistant, mock_zha, monkeypatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(notifier, "MAX_HELD", 2)
    hass.set_state(CoreState.starting)
    await _setup(hass, _settings(PHONE))
    await _report(hass, mock_zha, *[KARI_UNLOCKS] * 4)
    assert len(_warnings(caplog)) == 1

    phone = await _entity(hass, PHONE)
    await _started(hass)
    assert len(phone.sent) == 2


async def test_an_ignored_issue_stays_ignored_through_a_reload(hass: HomeAssistant, mock_zha) -> None:
    entry = await _setup(hass, _settings(PHONE))
    ir.async_ignore_issue(hass, DOMAIN, f"notify_channel_missing_{entry.entry_id}", True)
    dismissed = _issue(hass, entry).dismissed_version
    assert dismissed is not None

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()

    issue = _issue(hass, entry)
    assert issue.active is True
    assert issue.dismissed_version == dismissed


@pytest.mark.parametrize("how", ["removed", "disabled"])
async def test_the_issue_goes_with_the_entry(hass: HomeAssistant, mock_zha, how: str) -> None:
    entry = await _setup(hass, _settings(PHONE))
    assert _issue(hass, entry) is not None

    if how == "removed":
        await hass.config_entries.async_remove(entry.entry_id)
    else:
        await hass.config_entries.async_set_disabled_by(entry.entry_id, ConfigEntryDisabler.USER)
    await hass.async_block_till_done()

    assert _issue(hass, entry) is None


@pytest.mark.parametrize("language", ["en", "nb", "sv", "da"])
async def test_the_issue_is_translated(hass: HomeAssistant, language: str) -> None:
    strings = await async_get_translations(hass, language, "issues", [DOMAIN])
    prefix = f"component.{DOMAIN}.issues.{notifier.ISSUE_CHANNEL_MISSING}"
    # A missing translation comes back in English.
    english = await async_get_translations(hass, "en", "issues", [DOMAIN])
    assert (strings[f"{prefix}.title"] == english[f"{prefix}.title"]) is (language == "en")
    text = strings[f"{prefix}.description"].format(lock="Front door", channels=PHONE)
    assert "Front door" in text
    assert PHONE in text


# -- Silence when nobody touched the lock --


async def test_a_restart_with_a_restored_sensor_is_silent(hass: HomeAssistant, mock_zha) -> None:
    phone = await _entity(hass, PHONE)
    stored = {
        "user_name": "Kari",
        "user_slot": 5,
        "action": "unlock",
        "source": "keypad",
        "timestamp": "2026-09-19T15:04:05.123456+00:00",
    }
    mock_restore_cache_with_extra_data(hass, [(State(ACTIVITY_ENTITY_ID, "Kari unlocked with code"), stored)])
    hass.set_state(CoreState.starting)
    await _setup(hass, _settings(PHONE))
    hass.set_state(CoreState.running)
    hass.bus.async_fire(EVENT_HOMEASSISTANT_STARTED)
    await hass.async_block_till_done(wait_background_tasks=True)

    assert hass.states.get(ACTIVITY_ENTITY_ID).state == "Kari unlocked with code"
    assert phone.sent == []

    # The first unlock after a start is notified, the same person included.
    await _report(hass, mock_zha, KARI_UNLOCKS)
    assert phone.sent == [KARI]


async def _reload(hass: HomeAssistant, entry: MockConfigEntry, mock_zha, zha_entry: MockConfigEntry) -> None:
    assert await hass.config_entries.async_reload(entry.entry_id)


async def _reload_zha(hass: HomeAssistant, entry: MockConfigEntry, mock_zha, zha_entry: MockConfigEntry) -> None:
    zha_entry.mock_state(hass, ConfigEntryState.NOT_LOADED)
    await hass.async_block_till_done()
    mock_zha.device_proxies = {LOCK_IEEE: make_lock_proxy(cluster=FakeDoorLockCluster())}
    zha_entry.mock_state(hass, ConfigEntryState.LOADED)


async def _rebuild_device(hass: HomeAssistant, entry: MockConfigEntry, mock_zha, zha_entry: MockConfigEntry) -> None:
    """What "Reconfigure device" in ZHA does from HA 2026.7."""
    mock_zha.device_proxies[LOCK_IEEE].device = make_lock_proxy(cluster=FakeDoorLockCluster()).device
    async_dispatcher_send(hass, "zha_device_reconfigure_event", {"type": "zha_channel_cfg_done"})


async def _reconfigure(hass: HomeAssistant, entry: MockConfigEntry, mock_zha, zha_entry: MockConfigEntry) -> None:
    """Our own reconfigure flow, to another Connect Module."""
    mock_zha.device_proxies[SECOND_IEEE] = make_lock_proxy()
    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"device": SECOND_IEEE})
    assert result["reason"] == "reconfigure_successful"


@pytest.mark.parametrize("disturb", [_reload, _reload_zha, _rebuild_device, _reconfigure])
async def test_a_new_setup_is_silent(hass: HomeAssistant, mock_zha, zha_entry, disturb) -> None:
    phone = await _entity(hass, PHONE)
    entry = await _setup(hass, _settings(PHONE))
    await _report(hass, mock_zha, KARI_UNLOCKS)
    assert len(phone.sent) == 1
    before = entry.runtime_data

    await disturb(hass, entry, mock_zha, zha_entry)
    await hass.async_block_till_done(wait_background_tasks=True)

    assert entry.state is ConfigEntryState.LOADED
    assert entry.runtime_data is not before
    assert len(phone.sent) == 1

    lock_cluster(mock_zha, entry.data[CONF_IEEE]).deliver(ATTR_OPERATION_EVENT, KARI_UNLOCKS)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert len(phone.sent) == 2


async def test_new_settings_hold_from_the_next_event_without_a_reload(hass: HomeAssistant, mock_zha) -> None:
    phone = await _entity(hass, PHONE)
    tablet = await _entity(hass, TABLET)
    entry = await _setup(hass, _settings(PHONE))
    before = entry.runtime_data

    hass.config_entries.async_update_entry(
        entry, options={**entry.options, CONF_NOTIFY: _settings(TABLET, level=NOTIFY_LEVEL_ALL)}
    )
    await hass.async_block_till_done()
    await _report(hass, mock_zha, KARI_LOCKS)

    assert entry.runtime_data is before
    assert phone.sent == []
    assert [sent["message"] for sent in tablet.sent] == ["Kari locked with code"]
