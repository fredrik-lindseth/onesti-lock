"""Which lock a service call reaches, against a real Home Assistant.

tests/test_service_lookup.py covers the same rules under stubs. Here the
device ids come from Home Assistant's own device registry, filled by the
sensor platform, and the calls go through the real service layer with its
schema validation and translated errors. Each lock gets a recording
transport, so a test can see which lock a command went to without leaning
on how zha.py reaches ZHA.
"""

from __future__ import annotations

import pytest
import voluptuous as vol
from homeassistant.config_entries import SOURCE_IGNORE, ConfigEntryDisabler, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.translation import async_get_translations

from custom_components.onesti_lock.const import CONF_IEEE, CONF_RESERVED_SLOTS, DOMAIN
from custom_components.onesti_lock.zha import SEND_DELIVERED, SendOutcome
from tests_ha.conftest import LOCK_IEEE, make_lock_proxy
from tests_ha.plugin import MockConfigEntry

SECOND_LOCK_IEEE = "00:0d:6f:00:55:66:77:88"
SET_PIN_COMMAND = 0x0005


class RecordingTransport:
    """Stands in for ZhaLockTransport: every command reaches the lock."""

    def __init__(self) -> None:
        self.sent: list[tuple[int, dict]] = []

    async def send(self, command_id: int, params: dict) -> SendOutcome:
        self.sent.append((command_id, params))
        return SEND_DELIVERED


async def _setup_lock(
    hass: HomeAssistant, ieee: str, options: dict | None = None
) -> tuple[MockConfigEntry, RecordingTransport]:
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=2,
        unique_id=ieee,
        title=f"Onesti Lock ({ieee[-11:]})",
        data={CONF_IEEE: ieee},
        options={"slots": {}, **(options or {})},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    transport = RecordingTransport()
    entry.runtime_data.transport = transport
    return entry, transport


@pytest.fixture
async def two_locks(hass: HomeAssistant, mock_zha):
    mock_zha.device_proxies[SECOND_LOCK_IEEE] = make_lock_proxy()
    front = await _setup_lock(hass, LOCK_IEEE)
    back = await _setup_lock(hass, SECOND_LOCK_IEEE)
    return front, back


def _device_id(hass: HomeAssistant, entry: MockConfigEntry) -> str:
    """The lock's device, as the device selector in services.yaml offers it.

    Looked up by config entry: async_get_device(identifiers=...) raises a
    deprecation error in the current target, and this works in both.
    """
    devices = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    assert [device.identifiers for device in devices] == [{(DOMAIN, entry.entry_id)}]
    return devices[0].id


async def _set_name(hass: HomeAssistant, **target: str) -> None:
    await hass.services.async_call(
        DOMAIN, "set_name", {"slot": 5, "name": "Kari", **target}, blocking=True
    )


def _named(entry: MockConfigEntry) -> bool:
    return entry.options["slots"].get("5", {}).get("name") == "Kari"


async def test_two_locks_without_a_target_are_refused(hass: HomeAssistant, two_locks) -> None:
    (front, front_transport), (back, back_transport) = two_locks

    with pytest.raises(ServiceValidationError) as excinfo:
        await hass.services.async_call(
            DOMAIN, "set_pin", {"slot": 5, "name": "Kari", "code": "1234"}, blocking=True
        )

    assert excinfo.value.translation_key == "multiple_locks"
    assert excinfo.value.translation_placeholders == {"ieees": f"{LOCK_IEEE}, {SECOND_LOCK_IEEE}"}
    assert front_transport.sent == back_transport.sent == []
    assert not _named(front) and not _named(back)


async def test_the_refusal_names_both_locks(hass: HomeAssistant, two_locks) -> None:
    """The ieees placeholder is filled in the message a user sees."""
    with pytest.raises(ServiceValidationError) as excinfo:
        await _set_name(hass)

    assert LOCK_IEEE in str(excinfo.value)
    assert SECOND_LOCK_IEEE in str(excinfo.value)


async def test_device_id_picks_the_lock(hass: HomeAssistant, two_locks) -> None:
    (front, front_transport), (back, back_transport) = two_locks

    await hass.services.async_call(
        DOMAIN,
        "set_pin",
        {"slot": 5, "name": "Kari", "code": "1234", "device_id": _device_id(hass, back)},
        blocking=True,
    )

    assert front_transport.sent == []
    assert [command for command, _ in back_transport.sent] == [SET_PIN_COMMAND]
    assert _named(back) and not _named(front)


async def test_device_id_wins_over_ieee(hass: HomeAssistant, two_locks) -> None:
    (front, _), (back, _) = two_locks

    await _set_name(hass, device_id=_device_id(hass, back), ieee=LOCK_IEEE)

    assert _named(back) and not _named(front)


async def test_ieee_in_another_case_picks_the_lock(hass: HomeAssistant, two_locks) -> None:
    (front, _), (back, _) = two_locks

    await _set_name(hass, ieee=SECOND_LOCK_IEEE.upper())

    assert _named(back) and not _named(front)


async def test_a_device_from_another_integration_is_refused(hass: HomeAssistant, two_locks) -> None:
    """A device with no identifier of ours is not a lock the services know.

    The address is one no entry here owns: ZHA's own device for a lock
    that is set up here carries our identifier too on Home Assistant
    through 2026.7, where the shared zigbee connection makes the two one
    registry entry.
    """
    (front, _), (back, _) = two_locks
    other_ieee = "00:0d:6f:00:99:99:99:99"
    zha_entry = MockConfigEntry(domain="zha")
    zha_entry.add_to_hass(hass)
    zha_device = dr.async_get(hass).async_get_or_create(
        config_entry_id=zha_entry.entry_id,
        identifiers={("zha", other_ieee)},
        connections={(dr.CONNECTION_ZIGBEE, other_ieee)},
    )

    with pytest.raises(ServiceValidationError) as excinfo:
        await _set_name(hass, device_id=zha_device.id)

    assert excinfo.value.translation_key == "lock_not_found"
    assert not _named(front) and not _named(back)


async def test_unknown_ieee_is_refused(hass: HomeAssistant, two_locks) -> None:
    with pytest.raises(ServiceValidationError) as excinfo:
        await _set_name(hass, ieee="00:00:00:00:00:00:00:01")

    assert excinfo.value.translation_key == "lock_not_found_ieee"


async def test_one_lock_needs_no_target(hass: HomeAssistant, mock_zha) -> None:
    entry, _ = await _setup_lock(hass, LOCK_IEEE)

    await _set_name(hass)

    assert _named(entry)


async def _refused_without_a_target(hass: HomeAssistant) -> ServiceValidationError:
    with pytest.raises(ServiceValidationError) as excinfo:
        await hass.services.async_call(
            DOMAIN, "set_pin", {"slot": 5, "name": "Kari", "code": "1234"}, blocking=True
        )
    return excinfo.value


async def test_a_retrying_lock_still_needs_a_target(hass: HomeAssistant, mock_zha, two_locks) -> None:
    """The code meant for the front door must not go to the back door."""
    (front, _), (back, back_transport) = two_locks
    del mock_zha.device_proxies[LOCK_IEEE]
    await hass.config_entries.async_reload(front.entry_id)
    assert front.state is ConfigEntryState.SETUP_RETRY

    err = await _refused_without_a_target(hass)

    assert err.translation_key == "multiple_locks"
    assert err.translation_placeholders == {"ieees": f"{LOCK_IEEE}, {SECOND_LOCK_IEEE}"}
    assert back_transport.sent == []

    await _set_name(hass, ieee=SECOND_LOCK_IEEE)
    assert _named(back)
    await hass.config_entries.async_unload(front.entry_id)


async def test_a_disabled_lock_still_needs_a_target(hass: HomeAssistant, two_locks) -> None:
    (front, _), (_, back_transport) = two_locks
    await hass.config_entries.async_set_disabled_by(front.entry_id, ConfigEntryDisabler.USER)
    await hass.async_block_till_done()

    err = await _refused_without_a_target(hass)

    assert err.translation_key == "multiple_locks"
    assert LOCK_IEEE in str(err)
    assert back_transport.sent == []


async def test_an_ignored_discovery_is_not_a_lock(hass: HomeAssistant, mock_zha) -> None:
    entry, _ = await _setup_lock(hass, LOCK_IEEE)
    MockConfigEntry(domain=DOMAIN, unique_id=SECOND_LOCK_IEEE, source=SOURCE_IGNORE).add_to_hass(hass)

    await _set_name(hass)

    assert _named(entry)


async def test_a_lock_without_a_stored_address_is_listed_by_title(hass: HomeAssistant, mock_zha) -> None:
    """An entry from a newer major version does not load, and may look different."""
    await _setup_lock(hass, LOCK_IEEE)
    MockConfigEntry(domain=DOMAIN, version=3, title="Back door", data={}).add_to_hass(hass)

    err = await _refused_without_a_target(hass)

    assert err.translation_placeholders == {"ieees": f"{LOCK_IEEE}, Back door"}


SLOT_CALLS = {
    "set_pin": {"name": "Next", "code": "1234"},
    "clear_pin": {},
    "set_name": {"name": "Next"},
    "clear_slot": {},
}


@pytest.mark.parametrize("service", SLOT_CALLS)
@pytest.mark.parametrize("slot", [5.9, "5.9", True, None])
async def test_a_slot_that_is_no_whole_number_is_refused(
    hass: HomeAssistant, mock_zha, service: str, slot: object
) -> None:
    """5.9 used to act on slot 5, and True on slot 1."""
    slots = {str(number): {"name": "Guest", "has_pin": True} for number in (1, 5)}
    entry, transport = await _setup_lock(hass, LOCK_IEEE, {"slots": slots, CONF_RESERVED_SLOTS: 1})
    before = entry.options["slots"]

    with pytest.raises(vol.Invalid, match="expected a whole number.*slot"):
        await hass.services.async_call(DOMAIN, service, {**SLOT_CALLS[service], "slot": slot}, blocking=True)

    assert transport.sent == []
    assert entry.options["slots"] == before


@pytest.mark.parametrize("service", SLOT_CALLS)
@pytest.mark.parametrize("slot", ["5", 5.0])
async def test_a_slot_from_a_template_or_a_selector_is_read(
    hass: HomeAssistant, mock_zha, service: str, slot: object
) -> None:
    slots = {"5": {"name": "Guest", "has_pin": True}}
    entry, _ = await _setup_lock(hass, LOCK_IEEE, {"slots": slots})
    before = entry.options["slots"]["5"]

    await hass.services.async_call(DOMAIN, service, {**SLOT_CALLS[service], "slot": slot}, blocking=True)

    assert entry.options["slots"].get("5") != before


async def test_invalid_pin_names_the_lock_s_range(hass: HomeAssistant, mock_zha) -> None:
    """The translated message is filled in from the min and max placeholders.

    The fake lock reports 4-8 (conftest), which is also the fallback, so
    this holds whether or not the capabilities were read in time.
    """
    entry, transport = await _setup_lock(hass, LOCK_IEEE)

    with pytest.raises(ServiceValidationError) as excinfo:
        await hass.services.async_call(
            DOMAIN, "set_pin", {"slot": 5, "name": "Kari", "code": "123"}, blocking=True
        )

    assert excinfo.value.translation_key == "invalid_pin"
    assert excinfo.value.translation_placeholders == {"min": "4", "max": "8"}
    assert "4-8" in str(excinfo.value)
    assert transport.sent == []


@pytest.mark.parametrize(
    ("language", "set_pin_name"), [("en", "Set PIN code"), ("nb", "Sett PIN-kode")]
)
async def test_action_names_and_fields_come_from_the_translations(
    hass: HomeAssistant, mock_zha, language: str, set_pin_name: str
) -> None:
    """services.yaml holds no text, so the action dialog reads the translations.

    Every name and description was English in services.yaml before. They now
    live in strings.json and translations/*.json, and this is what proves
    Home Assistant finds them there for a custom integration.
    """
    await _setup_lock(hass, LOCK_IEEE)

    translations = await async_get_translations(hass, language, "services", {DOMAIN})

    prefix = f"component.{DOMAIN}.services"
    assert translations[f"{prefix}.set_pin.name"] == set_pin_name
    for action in ("set_pin", "clear_pin", "set_name", "clear_slot"):
        assert translations[f"{prefix}.{action}.description"].strip()
    for field in ("slot", "name", "code", "device_id", "ieee"):
        assert translations[f"{prefix}.set_pin.fields.{field}.name"].strip()
        assert translations[f"{prefix}.set_pin.fields.{field}.description"].strip()
