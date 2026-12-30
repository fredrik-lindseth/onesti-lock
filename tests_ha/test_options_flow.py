"""The options flow, driven through a real Home Assistant.

Each test runs OnestiLockOptionsFlow through hass.config_entries.options, so
HA's own flow manager handles menus, forms, schema validation, progress
tasks and entry updates. The coordinator is the real one created by
async_setup_entry. Only its transport is swapped for a fake, which stands
in for the Zigbee radio and records every command the flow sends.

The PIN steps run their command as a progress task. When it finishes, HA
calls the progress step again on its own, and the step answers with
progress_done pointing at the result or back at the form. The PIN tests
follow that whole path through HA's flow manager, success and failure alike.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from typing import Any

import pytest
import voluptuous as vol
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.translation import async_get_translations

from custom_components.onesti_lock.const import CONF_IEEE, CONF_NOTIFY, CONF_RESERVED_SLOTS, DOMAIN
from custom_components.onesti_lock.zha import SEND_DELIVERED, SEND_UNREACHED, SendOutcome, rejected
from tests_ha.conftest import LOCK_IEEE
from tests_ha.plugin import MockConfigEntry

SET_PIN_COMMAND = 0x0005
CLEAR_PIN_COMMAND = 0x0007


class FakeTransport:
    """Stands in for ZhaLockTransport.

    `result` is what send() returns, or an exception instance to raise.
    send() yields to the loop first, the way a radio round trip does, so the
    progress task is still running when the flow shows its spinner. With
    `instant` it finishes inside the eagerly started task instead. With a
    `gate`, send() holds until the test sets it, the way a sleeping lock
    keeps a command waiting.
    """

    def __init__(self) -> None:
        self.result: SendOutcome | BaseException = SEND_DELIVERED
        self.instant = False
        self.gate: asyncio.Event | None = None
        self.sent: list[tuple[int, dict]] = []

    def cluster(self) -> None:
        return None

    async def wake(self) -> None:
        return None

    async def send(self, command: int, params: dict) -> SendOutcome:
        self.sent.append((command, params))
        if self.gate is not None:
            await self.gate.wait()
        elif not self.instant:
            await asyncio.sleep(0)
        if isinstance(self.result, BaseException):
            raise self.result
        return self.result

    async def read_capabilities(self) -> dict[str, Any]:
        return {}


@pytest.fixture
def transport() -> FakeTransport:
    return FakeTransport()


@pytest.fixture
def entry_options() -> dict[str, Any]:
    """Options the entry starts with. Tests override this fixture."""
    return {"slots": {}}


@pytest.fixture
async def entry(
    hass: HomeAssistant, mock_zha, transport: FakeTransport, entry_options: dict[str, Any]
) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=2,
        unique_id=LOCK_IEEE,
        title="Onesti Lock (11:22:33:44)",
        data={CONF_IEEE: LOCK_IEEE},
        options=entry_options,
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    entry.runtime_data.transport = transport
    return entry


async def _open_step(hass: HomeAssistant, entry: MockConfigEntry, step: str) -> dict[str, Any]:
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.MENU
    return await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": step})


async def _finish_progress(hass: HomeAssistant, result: dict[str, Any]) -> dict[str, Any]:
    """Let the background task finish and return where HA took the flow.

    HA moves the flow off the progress step by itself when the task is done,
    and the frontend then calls configure to follow it. The assert checks the
    first half, the configure call is the second.
    """
    assert result["type"] is FlowResultType.SHOW_PROGRESS
    flow = _flow(hass, result)
    await hass.async_block_till_done()
    assert flow.cur_step["type"] is FlowResultType.SHOW_PROGRESS_DONE
    return await hass.config_entries.options.async_configure(result["flow_id"])


def _flow(hass: HomeAssistant, result: dict[str, Any]) -> Any:
    """The live options flow object behind a result.

    The flow manager has no public accessor for the handler, and _progress
    has held it under this name from the minimum target to current.
    """
    return hass.config_entries.options._progress[result["flow_id"]]


def _slot_choices(result: dict[str, Any]) -> dict[str, str]:
    """The options of the `slot` selector in a form result."""
    for key, validator in result["data_schema"].schema.items():
        if key == "slot":
            assert isinstance(validator, vol.In)
            return dict(validator.container)
    raise AssertionError("form has no slot field")


def _suggested(result: dict[str, Any]) -> dict[str, Any]:
    """Suggested values the form was re-rendered with."""
    return {
        str(key): key.description["suggested_value"]
        for key in result["data_schema"].schema
        if key.description and "suggested_value" in key.description
    }


def _pin_length(result: dict[str, Any]) -> tuple[str, str]:
    """{min} and {max} as the form sends them."""
    placeholders = result["description_placeholders"]
    return placeholders["min"], placeholders["max"]


async def _submit(hass: HomeAssistant, result: dict[str, Any], user_input: dict[str, Any]) -> dict[str, Any]:
    return await hass.config_entries.options.async_configure(result["flow_id"], user_input)


# -- Menu --


async def test_menu(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    result = await hass.config_entries.options.async_init(entry.entry_id)

    assert result["type"] is FlowResultType.MENU
    assert result["step_id"] == "init"
    assert result["menu_options"] == [
        "set_pin",
        "clear_pin",
        "name_slot",
        "forget_slot",
        "view_slots",
        "notifications",
        "settings",
    ]


# -- set_pin --


@pytest.mark.parametrize("code", ["123", "123456789", "12a4", ""])
async def test_set_pin_invalid_code_shows_error(
    hass: HomeAssistant, entry: MockConfigEntry, transport: FakeTransport, code: str
) -> None:
    result = await _open_step(hass, entry, "set_pin")
    user_input = {"slot": 4, "name": "Kari", "code": code}

    result = await hass.config_entries.options.async_configure(result["flow_id"], user_input)

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "set_pin"
    assert result["errors"] == {"code": "invalid_pin"}
    assert _pin_length(result) == ("4", "8")
    assert _suggested(result) == user_input
    assert transport.sent == []


async def test_set_pin_form_carries_the_length_range(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    result = await _open_step(hass, entry, "set_pin")

    # Sent with the first render too, so the form never shows a bare {min}.
    assert _pin_length(result) == ("4", "8")


REPORTED_6_TO_10 = {"slots": {}, "capabilities": {"min_pin_length": 6, "max_pin_length": 10}}


@pytest.mark.parametrize("entry_options", [REPORTED_6_TO_10])
@pytest.mark.parametrize("code", ["12345", "12345678901"])
async def test_set_pin_outside_reported_range_is_invalid_pin_with_placeholders(
    hass: HomeAssistant, entry: MockConfigEntry, transport: FakeTransport, code: str
) -> None:
    result = await _open_step(hass, entry, "set_pin")

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"slot": 4, "name": "Kari", "code": code}
    )

    assert result["errors"] == {"code": "invalid_pin"}
    assert _pin_length(result) == ("6", "10")
    assert transport.sent == []
    # The frontend fills the error text from the form's placeholders. Doing
    # the same with the translations HA loaded shows no brace survives.
    translations = await async_get_translations(hass, "en", "options", {DOMAIN})
    message = translations[f"component.{DOMAIN}.options.error.invalid_pin"]
    assert message.format(**result["description_placeholders"]) == "PIN code must be 6-10 digits"


@pytest.mark.parametrize("entry_options", [REPORTED_6_TO_10])
async def test_set_pin_inside_reported_range_is_sent(
    hass: HomeAssistant, entry: MockConfigEntry, transport: FakeTransport
) -> None:
    result = await _open_step(hass, entry, "set_pin")

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"slot": 4, "name": "Kari", "code": "1234567890"}
    )
    result = await _finish_progress(hass, result)

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert len(transport.sent) == 1


async def test_set_pin_completes_through_ha(
    hass: HomeAssistant, entry: MockConfigEntry, transport: FakeTransport
) -> None:
    result = await _open_step(hass, entry, "set_pin")

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"slot": 4, "name": "Kari", "code": "1234"}
    )
    result = await _finish_progress(hass, result)

    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_set_pin_valid_code_runs_progress_and_saves(
    hass: HomeAssistant, entry: MockConfigEntry, transport: FakeTransport
) -> None:
    result = await _open_step(hass, entry, "set_pin")
    assert result["type"] is FlowResultType.FORM

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"slot": 4, "name": "Kari", "code": "1234"}
    )
    assert result["step_id"] == "set_pin_progress"
    assert result["progress_action"] == "set_pin_progress"
    # Passed as progress_task, which HA has required since 2024.5.
    assert _flow(hass, result).async_get_progress_task() is not None
    result = await _finish_progress(hass, result)

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert transport.sent == [
        (SET_PIN_COMMAND, {"user_id": 4, "user_status": 1, "user_type": 0, "pin_code": "1234"})
    ]
    assert entry.options["slots"]["4"] == {"name": "Kari", "pin": "set", "has_pin": True}


@pytest.mark.parametrize(
    ("outcome", "error"),
    [
        (SEND_UNREACHED, "lock_unreachable"),
        (rejected(SET_PIN_COMMAND, object(), 1), "lock_rejected"),
        (rejected(SET_PIN_COMMAND, object(), 3), "lock_rejected_duplicate"),
        (rejected(SET_PIN_COMMAND, object(), 2), "lock_rejected_memory_full"),
        (TimeoutError(), "lock_unreachable"),
        (RuntimeError("radio on fire"), "unknown"),
    ],
    ids=["send_failed", "rejected", "duplicate", "memory_full", "timeout", "unexpected"],
)
async def test_set_pin_failure_returns_to_form_with_input(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    transport: FakeTransport,
    outcome: SendOutcome | BaseException,
    error: str,
) -> None:
    transport.result = outcome
    user_input = {"slot": 5, "name": "Ola", "code": "56789"}
    result = await _open_step(hass, entry, "set_pin")

    result = await hass.config_entries.options.async_configure(result["flow_id"], user_input)
    result = await _finish_progress(hass, result)

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "set_pin"
    assert result["errors"] == {"base": error}
    assert _suggested(result) == user_input
    assert "5" not in entry.options["slots"]


async def test_set_pin_can_retry_after_failure(
    hass: HomeAssistant, entry: MockConfigEntry, transport: FakeTransport
) -> None:
    transport.result = SEND_UNREACHED
    user_input = {"slot": 5, "name": "Ola", "code": "56789"}
    result = await _open_step(hass, entry, "set_pin")
    result = await hass.config_entries.options.async_configure(result["flow_id"], user_input)
    result = await _finish_progress(hass, result)
    assert result["errors"] == {"base": "lock_unreachable"}

    transport.result = SEND_DELIVERED
    result = await hass.config_entries.options.async_configure(result["flow_id"], user_input)
    result = await _finish_progress(hass, result)

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert len(transport.sent) == 2
    assert entry.options["slots"]["5"] == {"name": "Ola", "pin": "set", "has_pin": True}


# -- set_pin: which slot --

FIFTY = {"num_pin_users": 50}
# The lock answered without naming a limit. With no key at all, the mocked
# lock is asked during setup and says 50.
NO_LIMIT: dict[str, Any] = {}


def _slot_field(result: dict[str, Any]) -> tuple[Any, Any]:
    """The marker and the selector of the slot field."""
    ((marker, selector),) = [
        (key, value) for key, value in result["data_schema"].schema.items() if key == "slot"
    ]
    return marker, selector


@pytest.mark.parametrize(
    ("entry_options", "first", "last"),
    [
        ({"slots": {}, "capabilities": NO_LIMIT}, 3, 999),
        ({"slots": {}, "capabilities": FIFTY}, 3, 49),
        ({"slots": {}, "capabilities": FIFTY, CONF_RESERVED_SLOTS: 1}, 1, 49),
        ({"slots": {}, "capabilities": FIFTY, CONF_RESERVED_SLOTS: 2}, 2, 49),
    ],
)
async def test_set_pin_slot_is_an_empty_number_field(
    hass: HomeAssistant, entry: MockConfigEntry, first: int, last: int
) -> None:
    result = await _open_step(hass, entry, "set_pin")

    marker, selector = _slot_field(result)
    assert selector.serialize() == {
        "selector": {"number": {"min": first, "max": last, "step": 1, "mode": "box"}}
    }
    # Nothing is filled in: a slot we know nothing about may hold a code.
    assert marker.default is vol.UNDEFINED
    assert _suggested(result) == {}


@pytest.mark.parametrize("entry_options", [{"slots": {}, "capabilities": FIFTY}])
async def test_set_pin_reaches_the_last_slot(
    hass: HomeAssistant, entry: MockConfigEntry, transport: FakeTransport
) -> None:
    result = await _open_step(hass, entry, "set_pin")
    # As it comes from the frontend's JSON by way of the selector: a float.
    result = await _submit(hass, result, {"slot": 49.0, "name": "Kari", "code": "1234"})
    result = await _finish_progress(hass, result)

    assert result["type"] is FlowResultType.CREATE_ENTRY
    ((_, params),) = transport.sent
    assert params["user_id"] == 49
    assert isinstance(params["user_id"], int)


@pytest.mark.parametrize("slot", [-1, 0, 2, 4.5, 50, 999, float("inf"), float("nan")])
@pytest.mark.parametrize("entry_options", [{"slots": {}, "capabilities": FIFTY}])
async def test_set_pin_refuses_a_slot_outside_the_range(
    hass: HomeAssistant, entry: MockConfigEntry, transport: FakeTransport, slot: float
) -> None:
    result = await _open_step(hass, entry, "set_pin")

    result = await _submit(hass, result, {"slot": slot, "name": "Kari", "code": "1234"})

    assert result["step_id"] == "set_pin"
    assert result["errors"] == {"slot": "invalid_pin_slot"}
    assert _suggested(result)["name"] == "Kari"
    assert transport.sent == []
    translations = await async_get_translations(hass, "en", "options", {DOMAIN})
    message = translations[f"component.{DOMAIN}.options.error.invalid_pin_slot"]
    assert (
        message.format(**result["description_placeholders"])
        == "The slot must be a whole number between 3 and 49"
    )


async def test_set_pin_reports_both_fields_at_once(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    result = await _open_step(hass, entry, "set_pin")
    result = await _submit(hass, result, {"slot": 1, "name": "Kari", "code": "12"})
    assert result["errors"] == {"slot": "invalid_pin_slot", "code": "invalid_pin"}


@pytest.mark.parametrize(
    ("entry_options", "unknown"),
    [
        ({"slots": {}, "capabilities": NO_LIMIT}, True),
        ({"slots": {}, "capabilities": FIFTY}, False),
        # The same range as with no answer, but the lock has said so.
        ({"slots": {}, "capabilities": {"num_pin_users": 1000}}, False),
    ],
)
async def test_set_pin_says_when_the_capacity_is_unknown(
    hass: HomeAssistant, entry: MockConfigEntry, unknown: bool
) -> None:
    result = await _open_step(hass, entry, "set_pin")
    text = result["description_placeholders"]["capacity_unknown"]
    assert ("may refuse a high number" in text) is unknown
    assert bool(text) is unknown


@pytest.mark.parametrize("entry_options", [{"slots": {}, "capabilities": NO_LIMIT}])
async def test_set_pin_can_send_slot_999_when_the_capacity_is_unknown(
    hass: HomeAssistant, entry: MockConfigEntry, transport: FakeTransport
) -> None:
    result = await _open_step(hass, entry, "set_pin")
    result = await _submit(hass, result, {"slot": 999, "name": "Kari", "code": "1234"})
    await _finish_progress(hass, result)
    assert [params["user_id"] for _, params in transport.sent] == [999]


# Named and with a code, but above what a lock with fifty slots takes.
OUT_OF_REACH = {"666": {"name": "Tag", "has_pin": True}, "999": {"name": "Guest", "has_pin": True}}
IN_REACH = {
    "3": {"name": "Kari", "has_pin": True},
    "17": {"name": "", "pin": "used", "has_pin": True},
    "49": {"name": "Ola", "has_pin": False},
}
NONE_IN_REACH = "No slot from 3 to 49 has a name or a known PIN code."


@pytest.mark.parametrize(
    ("entry_options", "expected"),
    [
        pytest.param({"slots": slots, "capabilities": FIFTY}, expected, id=case)
        for case, slots, expected in (
            ("none", {}, NONE_IN_REACH),
            ("only_out_of_reach", OUT_OF_REACH, NONE_IN_REACH),
            (
                "both",
                {"1": {"name": "Admin", "has_pin": True}, **IN_REACH, **OUT_OF_REACH},
                "Slots 3-49 with a name or a known PIN code: 3 Kari, 17, 49 Ola",
            ),
        )
    ],
)
async def test_set_pin_shows_the_known_slots_it_can_reach(
    hass: HomeAssistant, entry: MockConfigEntry, expected: str
) -> None:
    """The text says which slots it covers, so it is true of 666 and 999 too."""
    result = await _open_step(hass, entry, "set_pin")
    assert result["description_placeholders"]["known_slots"] == expected


# -- set_pin: replacing what a slot holds --

SECRET = "83729164"
SEND_SECRET = (SET_PIN_COMMAND, {"user_id": 4, "user_status": 1, "user_type": 0, "pin_code": SECRET})


def _stored(name: str, pin: str) -> dict[str, Any]:
    return {"slots": {"4": {"name": name, "pin": pin, "has_pin": pin in ("set", "used")}}}


@pytest.mark.parametrize(
    ("entry_options", "row"),
    [
        (_stored("Kari", "set"), "Slot 4: Kari (PIN active)"),
        (_stored("", "set"), "Slot 4 (PIN active)"),
        (_stored("Kari", "used"), "Slot 4: Kari (PIN used on the lock)"),
        (_stored("", "used"), "Slot 4 (PIN used on the lock)"),
        (_stored("Kari", "unknown"), "Slot 4: Kari (PIN status unknown)"),
        (_stored("Ola", "unknown"), "Slot 4: Ola (PIN status unknown)"),
        (_stored("Ola", "cleared"), "Slot 4: Ola (no PIN)"),
    ],
)
async def test_set_pin_asks_before_replacing(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    transport: FakeTransport,
    caplog: pytest.LogCaptureFixture,
    row: str,
) -> None:
    caplog.set_level(logging.DEBUG)
    result = await _open_step(hass, entry, "set_pin")
    result = await _submit(hass, result, {"slot": 4, "name": "Kari", "code": SECRET})

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "set_pin_confirm"
    assert result["errors"] == {}
    assert result["description_placeholders"] == {"slot_status": row}
    assert SECRET not in repr(result)
    assert transport.sent == []

    result = await _submit(hass, result, {})
    result = await _finish_progress(hass, result)

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert transport.sent == [SEND_SECRET]
    assert entry.options["slots"]["4"] == {"name": "Kari", "pin": "set", "has_pin": True}
    assert SECRET not in caplog.text


@pytest.mark.parametrize("entry_options", [_stored("Kari", "cleared"), {"slots": {}}])
@pytest.mark.parametrize("name", ["Kari", " Kari "])
async def test_set_pin_does_not_ask_about_a_free_slot(
    hass: HomeAssistant, entry: MockConfigEntry, transport: FakeTransport, name: str
) -> None:
    result = await _open_step(hass, entry, "set_pin")
    result = await _submit(hass, result, {"slot": 4, "name": name, "code": SECRET})
    assert result["type"] is FlowResultType.SHOW_PROGRESS
    await _finish_progress(hass, result)
    assert transport.sent == [SEND_SECRET]
    assert entry.options["slots"]["4"]["name"] == "Kari"


@pytest.mark.parametrize("instant", [True, False])
@pytest.mark.parametrize("entry_options", [_stored("Ola", "set")])
async def test_a_confirmed_set_pin_is_sent_once_and_a_retry_once_more(
    hass: HomeAssistant, entry: MockConfigEntry, transport: FakeTransport, instant: bool
) -> None:
    """Through the confirmation, a failure and a retry.

    When the task is done on the first call, HA routes on within the submit
    of the confirmation and hands the next step that submit's empty input.
    """
    async def confirm(result: dict[str, Any]) -> dict[str, Any]:
        assert result["step_id"] == "set_pin_confirm"
        result = await _submit(hass, result, {})
        return result if instant else await _finish_progress(hass, result)

    transport.instant = instant
    transport.result = SEND_UNREACHED
    user_input = {"slot": 4, "name": "Kari", "code": SECRET}
    result = await _open_step(hass, entry, "set_pin")
    result = await confirm(await _submit(hass, result, user_input))

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "set_pin"
    assert result["errors"] == {"base": "lock_unreachable"}
    assert _suggested(result) == user_input
    assert SECRET not in repr(result["description_placeholders"])
    assert transport.sent == [SEND_SECRET]
    assert entry.options["slots"]["4"] == {"name": "Ola", "pin": "set", "has_pin": True}

    transport.result = SEND_DELIVERED
    result = await confirm(await _submit(hass, result, user_input))

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert transport.sent == [SEND_SECRET] * 2
    assert entry.options["slots"]["4"] == {"name": "Kari", "pin": "set", "has_pin": True}


async def test_a_slot_used_while_the_form_is_open_is_asked_about(
    hass: HomeAssistant, entry: MockConfigEntry, transport: FakeTransport
) -> None:
    result = await _open_step(hass, entry, "set_pin")
    entry.runtime_data.mark_pin_used(4)
    result = await _submit(hass, result, {"slot": 4, "name": "Kari", "code": SECRET})
    assert result["step_id"] == "set_pin_confirm"
    assert transport.sent == []


@pytest.mark.parametrize("entry_options", [_stored("Ola", "unknown")])
async def test_a_slot_that_changes_during_the_confirmation_is_shown_again(
    hass: HomeAssistant, entry: MockConfigEntry, transport: FakeTransport
) -> None:
    result = await _open_step(hass, entry, "set_pin")
    result = await _submit(hass, result, {"slot": 4, "name": "Kari", "code": SECRET})
    await entry.runtime_data.set_slot_name(4, "Nils")

    result = await _submit(hass, result, {})

    assert result["step_id"] == "set_pin_confirm"
    assert result["errors"] == {"base": "slot_changed"}
    assert result["description_placeholders"] == {"slot_status": "Slot 4: Nils (PIN status unknown)"}
    assert transport.sent == []

    result = await _submit(hass, result, {})
    await _finish_progress(hass, result)
    assert transport.sent == [SEND_SECRET]


@pytest.mark.parametrize("entry_options", [_stored("Ola", "set")])
async def test_a_slot_emptied_during_the_confirmation_is_filled(
    hass: HomeAssistant, entry: MockConfigEntry, transport: FakeTransport
) -> None:
    result = await _open_step(hass, entry, "set_pin")
    result = await _submit(hass, result, {"slot": 4, "name": "Kari", "code": SECRET})
    entry.runtime_data.forget_slot(4)
    result = await _submit(hass, result, {})
    await _finish_progress(hass, result)
    assert transport.sent == [SEND_SECRET]


@pytest.mark.parametrize(
    "entry_options",
    [{"slots": {"60": {"name": "Ola", "pin": "set", "has_pin": True}}, "capabilities": NO_LIMIT}],
)
async def test_a_capacity_read_during_the_confirmation_counts(
    hass: HomeAssistant, entry: MockConfigEntry, transport: FakeTransport
) -> None:
    user_input = {"slot": 60, "name": "Kari", "code": SECRET}
    result = await _open_step(hass, entry, "set_pin")
    result = await _submit(hass, result, user_input)
    assert result["step_id"] == "set_pin_confirm"
    entry.runtime_data.lock_capabilities = dict(FIFTY)

    result = await _submit(hass, result, {})

    assert result["step_id"] == "set_pin"
    assert result["errors"] == {"slot": "invalid_pin_slot"}
    assert _suggested(result) == user_input
    assert transport.sent == []


# -- Reserved slots --


@pytest.mark.parametrize(
    "entry_options",
    [
        {
            "slots": {
                "0": {"name": "Master", "has_pin": True},
                "1": {"name": "Admin", "has_pin": True},
                "2": {"name": "Spare", "has_pin": False},
                "3": {"name": "Kari", "has_pin": True},
                "500": {"name": "", "has_pin": True},
            }
        }
    ],
)
async def test_clear_pin_never_offers_reserved_slots(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    result = await _open_step(hass, entry, "clear_pin")

    assert result["type"] is FlowResultType.FORM
    assert _slot_choices(result) == {"3": "Slot 3: Kari (PIN active)", "500": "Slot 500 (PIN active)"}


# -- clear_pin --


async def test_clear_pin_without_active_slots_aborts(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    result = await _open_step(hass, entry, "clear_pin")

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "no_active_slots"


@pytest.mark.parametrize("entry_options", [{"slots": {"4": {"name": "Kari", "has_pin": True}}}])
async def test_clear_pin_completes_through_ha(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    result = await _open_step(hass, entry, "clear_pin")

    result = await hass.config_entries.options.async_configure(result["flow_id"], {"slot": "4"})
    result = await _finish_progress(hass, result)

    assert result["type"] is FlowResultType.CREATE_ENTRY


@pytest.mark.parametrize("entry_options", [{"slots": {"4": {"name": "Kari", "has_pin": True}}}])
async def test_clear_pin_clears_the_slot(
    hass: HomeAssistant, entry: MockConfigEntry, transport: FakeTransport
) -> None:
    result = await _open_step(hass, entry, "clear_pin")

    result = await hass.config_entries.options.async_configure(result["flow_id"], {"slot": "4"})
    assert result["step_id"] == "clear_pin_progress"
    assert result["progress_action"] == "clear_pin_progress"
    assert _flow(hass, result).async_get_progress_task() is not None
    result = await _finish_progress(hass, result)

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert transport.sent == [(CLEAR_PIN_COMMAND, {"user_id": 4})]
    # clear_pin, not clear_slot: the name stays.
    assert entry.options["slots"]["4"] == {"name": "Kari", "pin": "cleared", "has_pin": False}


@pytest.mark.parametrize(
    "entry_options",
    [
        {
            "slots": {
                "4": {"name": "Kari", "has_pin": True},
                "5": {"name": "Tag", "has_pin": False},
                "6": {"name": "", "has_pin": True},
                "7": {"name": "Ola", "pin": "used"},
                "8": {"name": "Per", "pin": "cleared"},
            }
        }
    ],
)
async def test_clear_pin_lists_the_slots_that_can_hold_a_pin(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    result = await _open_step(hass, entry, "clear_pin")

    # Slot 5 may hold only a tag, but also a code set on the keypad. Slot 8
    # was cleared from here.
    assert _slot_choices(result) == {
        "4": "Slot 4: Kari (PIN active)",
        "5": "Slot 5: Tag (PIN status unknown)",
        "6": "Slot 6 (PIN active)",
        "7": "Slot 7: Ola (PIN used on the lock)",
    }


@pytest.mark.parametrize("entry_options", [{"slots": {"5": {"name": "Kari", "has_pin": False}}}])
async def test_clear_pin_reaches_a_code_nobody_has_used(
    hass: HomeAssistant, entry: MockConfigEntry, transport: FakeTransport
) -> None:
    result = await _open_step(hass, entry, "clear_pin")

    result = await hass.config_entries.options.async_configure(result["flow_id"], {"slot": "5"})
    result = await _finish_progress(hass, result)

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert transport.sent == [(CLEAR_PIN_COMMAND, {"user_id": 5})]
    assert entry.options["slots"]["5"] == {"name": "Kari", "pin": "cleared", "has_pin": False}


@pytest.mark.parametrize("entry_options", [_stored("Kari", "cleared")])
async def test_a_cleared_slot_can_be_cleared_after_an_unanswered_set_pin(
    hass: HomeAssistant, entry: MockConfigEntry, transport: FakeTransport
) -> None:
    """The lock may have taken the code, so it must not be out of reach."""
    transport.result = SEND_UNREACHED
    result = await _open_step(hass, entry, "set_pin")
    result = await _submit(hass, result, {"slot": 4, "name": "Kari", "code": SECRET})
    result = await _finish_progress(hass, result)
    assert result["errors"] == {"base": "lock_unreachable"}

    result = await _open_step(hass, entry, "clear_pin")

    assert _slot_choices(result) == {"4": "Slot 4: Kari (PIN status unknown)"}


@pytest.mark.parametrize("entry_options", [{"slots": {"5": {"name": "Tag", "pin": "cleared"}}}])
async def test_clear_pin_with_only_cleared_slots_aborts(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    result = await _open_step(hass, entry, "clear_pin")

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "no_active_slots"


@pytest.mark.parametrize("entry_options", [{"slots": {"4": {"name": "Kari", "has_pin": True}}}])
@pytest.mark.parametrize(
    ("outcome", "error"),
    [
        (SEND_UNREACHED, "lock_unreachable"),
        (rejected(CLEAR_PIN_COMMAND, object(), 1), "lock_rejected"),
        (TimeoutError(), "lock_unreachable"),
        (RuntimeError("radio on fire"), "unknown"),
    ],
    ids=["send_failed", "rejected", "timeout", "unexpected"],
)
async def test_clear_pin_failure_returns_to_form_with_input(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    transport: FakeTransport,
    outcome: SendOutcome | BaseException,
    error: str,
) -> None:
    transport.result = outcome
    result = await _open_step(hass, entry, "clear_pin")

    result = await hass.config_entries.options.async_configure(result["flow_id"], {"slot": "4"})
    result = await _finish_progress(hass, result)

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "clear_pin"
    assert result["errors"] == {"base": error}
    assert _suggested(result) == {"slot": "4"}
    assert entry.options["slots"]["4"] == {"name": "Kari", "pin": "set", "has_pin": True}


@pytest.mark.parametrize("entry_options", [{"slots": {"4": {"name": "Kari", "has_pin": True}}}])
async def test_clear_pin_can_retry_after_failure(
    hass: HomeAssistant, entry: MockConfigEntry, transport: FakeTransport
) -> None:
    transport.result = TimeoutError()
    result = await _open_step(hass, entry, "clear_pin")
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"slot": "4"})
    result = await _finish_progress(hass, result)
    assert result["errors"] == {"base": "lock_unreachable"}

    transport.result = SEND_DELIVERED
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"slot": "4"})
    result = await _finish_progress(hass, result)

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert len(transport.sent) == 2
    assert entry.options["slots"]["4"]["has_pin"] is False


# -- A task that is done before the spinner shows --
#
# HA starts tasks eagerly, so a command that never waits finishes inside the
# submit. The progress step then answers progress_done at once, and HA follows
# it within the same configure call, passing the submitted input along.


@pytest.mark.parametrize(("outcome", "error"), [(SEND_DELIVERED, None), (SEND_UNREACHED, "lock_unreachable")])
async def test_set_pin_instant_task(
    hass: HomeAssistant, entry: MockConfigEntry, transport: FakeTransport, outcome: SendOutcome, error: str | None
) -> None:
    transport.instant = True
    transport.result = outcome
    user_input = {"slot": 5, "name": "Ola", "code": "56789"}
    result = await _open_step(hass, entry, "set_pin")

    result = await hass.config_entries.options.async_configure(result["flow_id"], user_input)

    if error is None:
        assert result["type"] is FlowResultType.CREATE_ENTRY
    else:
        assert result["type"] is FlowResultType.FORM
        assert result["errors"] == {"base": error}
        assert _suggested(result) == user_input
    assert len(transport.sent) == 1


@pytest.mark.parametrize("entry_options", [{"slots": {"4": {"name": "Kari", "has_pin": True}}}])
@pytest.mark.parametrize(("outcome", "error"), [(SEND_DELIVERED, None), (SEND_UNREACHED, "lock_unreachable")])
async def test_clear_pin_instant_task(
    hass: HomeAssistant, entry: MockConfigEntry, transport: FakeTransport, outcome: SendOutcome, error: str | None
) -> None:
    transport.instant = True
    transport.result = outcome
    result = await _open_step(hass, entry, "clear_pin")

    result = await hass.config_entries.options.async_configure(result["flow_id"], {"slot": "4"})

    if error is None:
        assert result["type"] is FlowResultType.CREATE_ENTRY
    else:
        assert result["type"] is FlowResultType.FORM
        assert result["errors"] == {"base": error}
        assert _suggested(result) == {"slot": "4"}
    # One send only: the form must not restart the task on the routed input.
    assert len(transport.sent) == 1


# -- name_slot --


@pytest.mark.parametrize("slot", [0, 999])
async def test_name_slot_accepts_every_slot(hass: HomeAssistant, entry: MockConfigEntry, slot: int) -> None:
    result = await _open_step(hass, entry, "name_slot")

    result = await hass.config_entries.options.async_configure(result["flow_id"], {"slot": slot, "name": " Kari "})

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options["slots"][str(slot)] == {"name": "Kari", "pin": "unknown", "has_pin": False}


@pytest.mark.parametrize("slot", [1000, -1])
async def test_name_slot_rejects_out_of_range(hass: HomeAssistant, entry: MockConfigEntry, slot: int) -> None:
    result = await _open_step(hass, entry, "name_slot")
    user_input = {"slot": slot, "name": "Kari"}

    result = await hass.config_entries.options.async_configure(result["flow_id"], user_input)

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "name_slot"
    assert result["errors"] == {"slot": "invalid_slot"}
    assert _suggested(result) == user_input
    assert str(slot) not in entry.options["slots"]


@pytest.mark.parametrize(
    "entry_options",
    [{"slots": {"0": {"name": "Master Kari", "has_pin": False}, "4": {"name": "Ola", "has_pin": True}}}],
)
async def test_name_slot_empty_name_removes_it(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    for slot in (0, 4):
        result = await _open_step(hass, entry, "name_slot")
        result = await hass.config_entries.options.async_configure(result["flow_id"], {"slot": slot, "name": ""})
        assert result["type"] is FlowResultType.CREATE_ENTRY

    # A slot left with neither name nor PIN is dropped, one with a PIN stays.
    assert entry.options["slots"] == {"4": {"name": "", "pin": "set", "has_pin": True}}


async def test_name_slot_name_defaults_to_empty(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    result = await _open_step(hass, entry, "name_slot")

    result = await hass.config_entries.options.async_configure(result["flow_id"], {"slot": 7})

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert "7" not in entry.options["slots"]


# -- forget_slot --


@pytest.mark.parametrize(
    "entry_options",
    [
        {
            "slots": {
                "0": {"name": "", "pin": "used"},
                "1": {"name": "Admin", "pin": "unknown"},
                "4": {"name": "Kari", "pin": "set"},
                "999": {"name": "Ola", "pin": "cleared"},
            }
        }
    ],
)
@pytest.mark.parametrize("slot", ["0", "1", "4", "999"])
async def test_forget_slot_drops_a_known_slot_and_sends_nothing(
    hass: HomeAssistant, entry: MockConfigEntry, transport: FakeTransport, slot: str
) -> None:
    """Master slots too, which nothing else here can get rid of."""
    result = await _open_step(hass, entry, "forget_slot")
    assert _slot_choices(result) == {
        "0": "Slot 0: Master (PIN used on the lock)",
        "1": "Slot 1: Admin (master) (PIN status unknown)",
        "4": "Slot 4: Kari (PIN active)",
        "999": "Slot 999: Ola (no PIN)",
    }

    result = await hass.config_entries.options.async_configure(result["flow_id"], {"slot": slot})
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert set(entry.options["slots"]) == {"0", "1", "4", "999"} - {slot}
    unique_id = f"{entry.entry_id}-slot-{slot}"
    assert er.async_get(hass).async_get_entity_id("sensor", DOMAIN, unique_id) is None
    assert transport.sent == []


@pytest.mark.parametrize("entry_options", [_stored("Kari", "unknown")])
async def test_forget_slot_leaves_a_new_user_alone(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    result = await _open_step(hass, entry, "forget_slot")
    await entry.runtime_data.set_slot_name(4, "Nils")

    result = await _submit(hass, result, {"slot": "4"})

    assert result["step_id"] == "forget_slot"
    assert result["errors"] == {"base": "slot_changed"}
    assert _slot_choices(result) == {"4": "Slot 4: Nils (PIN status unknown)"}
    assert _suggested(result) == {"slot": "4"}
    assert entry.options["slots"]["4"]["name"] == "Nils"

    result = await _submit(hass, result, {"slot": "4"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options["slots"] == {}


@pytest.mark.parametrize("entry_options", [_stored("Kari", "unknown")])
@pytest.mark.parametrize("change", ["mark_pin_used", "forget_slot"])
async def test_forget_slot_goes_on_when_the_user_is_the_same_or_gone(
    hass: HomeAssistant, entry: MockConfigEntry, change: str
) -> None:
    result = await _open_step(hass, entry, "forget_slot")
    getattr(entry.runtime_data, change)(4)

    result = await _submit(hass, result, {"slot": "4"})

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options["slots"] == {}


async def test_forget_slot_with_nothing_known_aborts(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    result = await _open_step(hass, entry, "forget_slot")

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "no_known_slots"


@pytest.mark.parametrize(
    ("language", "warning"),
    [
        ("en", "keeps opening the door"),
        ("nb", "åpner fortsatt døren"),
        ("sv", "öppnar fortfarande dörren"),
        ("da", "åbner stadig døren"),
    ],
)
async def test_forget_slot_says_that_the_code_still_works(
    hass: HomeAssistant, entry: MockConfigEntry, language: str, warning: str
) -> None:
    texts = await async_get_translations(hass, language, "options", {DOMAIN})

    assert warning in texts[f"component.{DOMAIN}.options.step.forget_slot.description"]


# -- view_slots --

VIEW_SLOTS_OPTIONS = {
    "slots": {
        "0": {"name": "Kari", "has_pin": True},
        "3": {"name": "Ola", "has_pin": True},
        "4": {"name": "Tag", "has_pin": False},
    }
}


@pytest.mark.parametrize("entry_options", [VIEW_SLOTS_OPTIONS])
@pytest.mark.parametrize(
    ("language", "expected"),
    [
        (
            "en",
            [
                "Slot 0: Kari (master) (PIN active)",
                "Slot 1: Master",
                "Slot 2: Master",
                "Slot 3: **Ola** (PIN active)",
                "Slot 4: Tag (PIN status unknown)",
            ],
        ),
        (
            "nb",
            [
                "Slot 0: Kari (master) (PIN aktiv)",
                "Slot 1: Master",
                "Slot 2: Master",
                "Slot 3: **Ola** (PIN aktiv)",
                "Slot 4: Tag (ukjent PIN-status)",
            ],
        ),
        (
            "sv",
            [
                "Plats 0: Kari (master) (PIN aktiv)",
                "Plats 1: Master",
                "Plats 2: Master",
                "Plats 3: **Ola** (PIN aktiv)",
                "Plats 4: Tag (okänd PIN-status)",
            ],
        ),
        (
            "da",
            [
                "Plads 0: Kari (master) (PIN aktiv)",
                "Plads 1: Master",
                "Plads 2: Master",
                "Plads 3: **Ola** (PIN aktiv)",
                "Plads 4: Tag (ukendt PIN-status)",
            ],
        ),
    ],
)
async def test_view_slots_text_per_language(
    hass: HomeAssistant, entry: MockConfigEntry, language: str, expected: list[str]
) -> None:
    hass.config.language = language

    result = await _open_step(hass, entry, "view_slots")

    assert result["type"] is FlowResultType.FORM
    assert result["description_placeholders"]["slot_status"].split("\n") == expected


@pytest.mark.parametrize(
    ("language", "none_known"),
    [
        ("en", "No user slot has a name or a known PIN code."),
        ("nb", "Ingen brukerslot har navn eller kjent PIN-kode."),
        ("sv", "Ingen användarplats har ett namn eller en känd PIN-kod."),
        ("da", "Ingen brugerplads har et navn eller en kendt PIN-kode."),
    ],
)
# A named master slot is listed with the master slots, and is no user slot.
@pytest.mark.parametrize("entry_options", [{"slots": {"0": {"name": "Kari", "has_pin": False}}}])
async def test_view_slots_says_when_no_user_slot_is_known(
    hass: HomeAssistant, entry: MockConfigEntry, language: str, none_known: str
) -> None:
    hass.config.language = language

    result = await _open_step(hass, entry, "view_slots")

    lines = result["description_placeholders"]["slot_status"].split("\n")
    assert len(lines) == 4
    assert " 0: Kari (master) (" in lines[0]
    assert lines[3] == none_known


@pytest.mark.parametrize(
    ("entry_options", "expected"),
    [
        (
            {"slots": {"1": {"name": "Kari", "has_pin": True}}, CONF_RESERVED_SLOTS: 1},
            ["Slot 0: Master", "Slot 1: **Kari** (PIN active)"],
        ),
        (
            {
                "slots": {"1": {"name": "Kari", "has_pin": True}, "3": {"name": "Ola", "has_pin": False}},
                CONF_RESERVED_SLOTS: 3,
            },
            ["Slot 0: Master", "Slot 1: Kari (master) (PIN active)", "Slot 2: Master", "Slot 3: Ola (PIN status unknown)"],
        ),
    ],
)
async def test_view_slots_follows_reserved_slots(
    hass: HomeAssistant, entry: MockConfigEntry, expected: list[str]
) -> None:
    result = await _open_step(hass, entry, "view_slots")

    assert result["description_placeholders"]["slot_status"].split("\n") == expected


PIN_WITHOUT_A_NAME = {"slots": {"4": {"name": "", "has_pin": True}}}


@pytest.mark.parametrize("entry_options", [PIN_WITHOUT_A_NAME])
async def test_a_pin_without_a_name_is_not_listed_as_vacant(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    """In View user slots, and in Set PIN, where it holds a live code."""
    result = await _open_step(hass, entry, "view_slots")
    lines = result["description_placeholders"]["slot_status"].split("\n")
    assert lines[3:] == ["Slot 4 (PIN active)"]

    result = await _open_step(hass, entry, "set_pin")
    assert result["description_placeholders"]["known_slots"].endswith(": 4")


KNOWN_FAR_APART = {
    "slots": {
        "1": {"name": "Kari", "has_pin": False},
        "666": {"name": "Ola", "has_pin": True},
        "700": {"name": "", "has_pin": True},
        "999": {"name": "Tag", "has_pin": False},
    }
}


@pytest.mark.parametrize("entry_options", [KNOWN_FAR_APART])
async def test_view_slots_lists_every_known_slot(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    result = await _open_step(hass, entry, "view_slots")

    lines = result["description_placeholders"]["slot_status"].split("\n")
    assert lines[1] == "Slot 1: Kari (master) (PIN status unknown)"
    assert lines[3:] == [
        "Slot 666: **Ola** (PIN active)",
        "Slot 700 (PIN active)",
        "Slot 999: Tag (PIN status unknown)",
    ]


async def test_view_slots_submit_returns_to_menu(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    result = await _open_step(hass, entry, "view_slots")

    result = await hass.config_entries.options.async_configure(result["flow_id"], {})

    assert result["type"] is FlowResultType.MENU
    assert result["step_id"] == "init"


# -- settings --


@pytest.mark.parametrize(
    ("entry_options", "default"),
    [({"slots": {}}, 3), ({"slots": {}, CONF_RESERVED_SLOTS: 2}, 2)],
)
async def test_settings_default_is_current_value(
    hass: HomeAssistant, entry: MockConfigEntry, default: int
) -> None:
    result = await _open_step(hass, entry, "settings")

    assert result["type"] is FlowResultType.FORM
    assert next(iter(result["data_schema"].schema)).default() == default


@pytest.mark.parametrize(
    "entry_options",
    [
        {
            "slots": {
                "0": {"name": "Kari", "pin": "set", "has_pin": True},
                "4": {"name": "Ola", "pin": "set", "has_pin": True},
            }
        }
    ],
)
@pytest.mark.parametrize("submitted", [1, "1"])
async def test_settings_stores_reserved_slots_and_keeps_slots(
    hass: HomeAssistant, entry: MockConfigEntry, entry_options: dict[str, Any], submitted: int | str
) -> None:
    result = await _open_step(hass, entry, "settings")

    result = await hass.config_entries.options.async_configure(result["flow_id"], {CONF_RESERVED_SLOTS: submitted})

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_RESERVED_SLOTS] == 1
    assert entry.options["slots"] == entry_options["slots"]


@pytest.mark.parametrize("value", [0, 4])
async def test_settings_rejects_out_of_bounds(hass: HomeAssistant, entry: MockConfigEntry, value: int) -> None:
    result = await _open_step(hass, entry, "settings")

    with pytest.raises(vol.Invalid):
        await hass.config_entries.options.async_configure(result["flow_id"], {CONF_RESERVED_SLOTS: value})

    assert CONF_RESERVED_SLOTS not in entry.options


# -- Closing the dialog while a write runs --
#
# Closing the dialog aborts the flow, and HA cancels its progress task. The
# command may already have reached the lock by then, so the write itself must
# run to the end and save, and only the waiting is cancelled.


@pytest.mark.parametrize("entry_options", [{"slots": {"4": {"name": "Kari", "has_pin": True}}}])
@pytest.mark.parametrize(
    ("step", "user_input", "action", "saved"),
    [
        ("set_pin", {"slot": 5, "name": "Ola", "code": "56789"}, "setting PIN", {"name": "Ola", "pin": "set", "has_pin": True}),
        ("clear_pin", {"slot": "4"}, "clearing PIN", {"name": "Kari", "pin": "cleared", "has_pin": False}),
    ],
    ids=["set_pin", "clear_pin"],
)
async def test_closing_the_dialog_lets_the_write_finish(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    transport: FakeTransport,
    caplog: pytest.LogCaptureFixture,
    step: str,
    user_input: dict[str, Any],
    action: str,
    saved: dict[str, Any],
) -> None:
    caplog.set_level(logging.DEBUG, logger="custom_components.onesti_lock")
    transport.gate = asyncio.Event()
    result = await _open_step(hass, entry, step)
    result = await hass.config_entries.options.async_configure(result["flow_id"], user_input)
    assert result["type"] is FlowResultType.SHOW_PROGRESS
    progress_task = _flow(hass, result).async_get_progress_task()

    hass.config_entries.options.async_abort(result["flow_id"])
    with contextlib.suppress(asyncio.CancelledError):
        await progress_task
    assert progress_task.cancelled()
    assert "keeps running" in caplog.text

    transport.gate.set()
    await hass.async_block_till_done()

    assert entry.options["slots"][str(user_input["slot"])] == saved
    assert f"Finished {action} on slot {user_input['slot']}" in caplog.text


# -- Two paths, one flow object --


@pytest.mark.parametrize("entry_options", [{"slots": {"4": {"name": "Kari", "has_pin": True}}}])
async def test_set_pin_failure_does_not_reach_clear_pin(
    hass: HomeAssistant, entry: MockConfigEntry, transport: FakeTransport
) -> None:
    """set_pin and clear_pin keep separate input and errors.

    The dialog cannot move from one to the other, so the handler's steps are
    called directly here. That is the object both paths once shared state on.
    """
    transport.result = SEND_UNREACHED
    set_input = {"slot": 5, "name": "Ola", "code": "56789"}
    result = await _open_step(hass, entry, "set_pin")
    flow = _flow(hass, result)
    result = await hass.config_entries.options.async_configure(result["flow_id"], set_input)
    result = await _finish_progress(hass, result)
    assert result["errors"] == {"base": "lock_unreachable"}

    form = await flow.async_step_clear_pin()
    assert form["errors"] == {}
    assert _suggested(form) == {}

    await flow.async_step_clear_pin({"slot": "4"})
    await hass.async_block_till_done()
    await flow.async_step_clear_pin_progress()
    form = await flow.async_step_clear_pin()
    assert form["errors"] == {"base": "lock_unreachable"}
    assert _suggested(form) == {"slot": "4"}
    assert transport.sent[-1] == (CLEAR_PIN_COMMAND, {"user_id": 4})

    # And the set_pin input survived the clear attempt untouched.
    transport.result = SEND_DELIVERED
    await flow.async_step_set_pin_progress()
    await hass.async_block_till_done()
    await flow.async_step_set_pin_progress()
    assert transport.sent[-1][1]["user_id"] == 5
    assert entry.options["slots"]["5"] == {"name": "Ola", "pin": "set", "has_pin": True}


# -- Two dialogs at once --


@pytest.mark.parametrize("entry_options", [{"slots": {"4": {"name": "Kari", "has_pin": True}}}])
async def test_concurrent_flows_keep_both_writes(
    hass: HomeAssistant, entry: MockConfigEntry, transport: FakeTransport
) -> None:
    transport.gate = asyncio.Event()
    set_result = await _open_step(hass, entry, "set_pin")
    clear_result = await _open_step(hass, entry, "clear_pin")
    set_result = await hass.config_entries.options.async_configure(
        set_result["flow_id"], {"slot": 5, "name": "Ola", "code": "56789"}
    )
    clear_result = await hass.config_entries.options.async_configure(clear_result["flow_id"], {"slot": "4"})
    assert set_result["type"] is FlowResultType.SHOW_PROGRESS
    assert clear_result["type"] is FlowResultType.SHOW_PROGRESS

    transport.gate.set()
    set_result = await _finish_progress(hass, set_result)
    clear_result = await _finish_progress(hass, clear_result)

    assert set_result["type"] is FlowResultType.CREATE_ENTRY
    assert clear_result["type"] is FlowResultType.CREATE_ENTRY
    assert sorted(command for command, _ in transport.sent) == [SET_PIN_COMMAND, CLEAR_PIN_COMMAND]
    # Each result dialog saved the options as they stood when it finished,
    # so neither wrote the other's change back out.
    assert entry.options["slots"] == {
        "4": {"name": "Kari", "pin": "cleared", "has_pin": False},
        "5": {"name": "Ola", "pin": "set", "has_pin": True},
    }


# -- An entry that is not running --


async def test_options_flow_aborts_when_the_lock_is_missing_from_zha(
    hass: HomeAssistant, entry: MockConfigEntry, mock_zha
) -> None:
    """A lock gone from ZHA leaves the entry in SETUP_RETRY.

    Every step reads the coordinator from entry.runtime_data, which Home
    Assistant only sets while the entry is loaded, so the menu has to say
    that instead of raising AttributeError behind "Unknown error".
    """
    mock_zha.device_proxies = {}
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_RETRY

    result = await hass.config_entries.options.async_init(entry.entry_id)

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "lock_not_loaded"
    translations = await async_get_translations(hass, "en", "options", {DOMAIN})
    assert translations[f"component.{DOMAIN}.options.abort.lock_not_loaded"].strip()


async def test_options_flow_aborts_when_the_entry_is_unloaded(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()

    result = await hass.config_entries.options.async_init(entry.entry_id)

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "lock_not_loaded"


# -- A reload while a write is running --


@pytest.mark.parametrize("entry_options", [{"slots": {"4": {"name": "Kari", "has_pin": True}}}])
async def test_reload_during_a_write_keeps_it(
    hass: HomeAssistant, entry: MockConfigEntry, transport: FakeTransport
) -> None:
    """A PIN write survives the entry being reloaded under it.

    The write is not cancelled: the code may already be in the lock. It
    finishes on the coordinator that started it and saves into the entry,
    and the coordinator the reload built must save on top of that, not on
    top of the slots as they were when it loaded.
    """
    transport.gate = asyncio.Event()
    result = await _open_step(hass, entry, "set_pin")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"slot": 5, "name": "Ola", "code": "56789"}
    )
    assert result["type"] is FlowResultType.SHOW_PROGRESS

    # No async_block_till_done here: the write is still waiting on the gate,
    # and waiting for it before the gate is set hangs the test.
    await hass.config_entries.async_reload(entry.entry_id)
    assert entry.state is ConfigEntryState.LOADED
    reloaded = entry.runtime_data

    transport.gate.set()
    await hass.async_block_till_done()
    assert entry.options["slots"]["5"] == {"name": "Ola", "pin": "set", "has_pin": True}
    # The sensors read the coordinator the reload built, so it holds the
    # write too, not only the entry.
    assert reloaded.get_slot(5) == {"name": "Ola", "pin": "set", "has_pin": True}

    # Its own next write goes on top, rather than over, the saved write.
    await reloaded.clear_pin(4)

    assert entry.options["slots"] == {
        "4": {"name": "Kari", "pin": "cleared", "has_pin": False},
        "5": {"name": "Ola", "pin": "set", "has_pin": True},
    }


async def test_concurrent_set_pin_flows_keep_their_own_input(
    hass: HomeAssistant, entry: MockConfigEntry, transport: FakeTransport
) -> None:
    transport.gate = asyncio.Event()
    first = await _open_step(hass, entry, "set_pin")
    second = await _open_step(hass, entry, "set_pin")
    first = await hass.config_entries.options.async_configure(
        first["flow_id"], {"slot": 4, "name": "Kari", "code": "1234"}
    )
    second = await hass.config_entries.options.async_configure(
        second["flow_id"], {"slot": 5, "name": "Ola", "code": "56789"}
    )

    transport.gate.set()
    await _finish_progress(hass, first)
    await _finish_progress(hass, second)

    assert sorted(params["user_id"] for _, params in transport.sent) == [4, 5]
    assert entry.options["slots"] == {
        "4": {"name": "Kari", "pin": "set", "has_pin": True},
        "5": {"name": "Ola", "pin": "set", "has_pin": True},
    }


# -- What changes while a write waits its turn --
#
# Writes to one lock go one at a time, and a sleeping lock can hold the first
# for a long while. What the dialog checked before it joined the queue may no
# longer be true when its turn comes.


@pytest.fixture
async def busy(hass: HomeAssistant, entry: MockConfigEntry, transport: FakeTransport) -> asyncio.Event:
    """A write to slot 9 that holds the queue until the event is set."""
    transport.gate = asyncio.Event()
    hass.async_create_task(entry.runtime_data.set_pin(9, "Per", "2222"))
    assert _sent_slots(transport) == [9]
    return transport.gate


def _sent_slots(transport: FakeTransport) -> list[int]:
    return [params["user_id"] for _, params in transport.sent]


async def test_two_dialogs_on_one_free_slot(
    hass: HomeAssistant, entry: MockConfigEntry, transport: FakeTransport, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    transport.gate = asyncio.Event()
    first = await _open_step(hass, entry, "set_pin")
    second = await _open_step(hass, entry, "set_pin")
    first = await _submit(hass, first, {"slot": 4, "name": "Kari", "code": "1234"})
    user_input = {"slot": 4, "name": "Ola", "code": SECRET}
    second = await _submit(hass, second, user_input)

    transport.gate.set()
    first = await _finish_progress(hass, first)
    second = await _finish_progress(hass, second)

    assert first["type"] is FlowResultType.CREATE_ENTRY
    assert second["step_id"] == "set_pin"
    assert second["errors"] == {"base": "slot_changed"}
    assert _suggested(second) == user_input
    assert "4 Kari" in second["description_placeholders"]["known_slots"]
    assert _sent_slots(transport) == [4]
    assert entry.options["slots"]["4"]["name"] == "Kari"
    assert SECRET not in caplog.text

    # Going on asks about the code that is there now, and then sends once.
    second = await _submit(hass, second, user_input)
    assert second["step_id"] == "set_pin_confirm"
    assert second["description_placeholders"] == {"slot_status": "Slot 4: Kari (PIN active)"}
    # The gate is open, so the write is done within the submit.
    second = await _submit(hass, second, {})
    assert second["type"] is FlowResultType.CREATE_ENTRY
    assert transport.sent[1:] == [SEND_SECRET]


@pytest.mark.parametrize("entry_options", [_stored("Ola", "set")])
async def test_a_confirmed_slot_that_changes_in_the_queue_is_not_replaced(
    hass: HomeAssistant, entry: MockConfigEntry, transport: FakeTransport, busy: asyncio.Event
) -> None:
    result = await _open_step(hass, entry, "set_pin")
    result = await _submit(hass, result, {"slot": 4, "name": "Kari", "code": SECRET})
    result = await _submit(hass, result, {})
    await entry.runtime_data.set_slot_name(4, "Nils")

    busy.set()
    result = await _finish_progress(hass, result)

    assert result["errors"] == {"base": "slot_changed"}
    assert _sent_slots(transport) == [9]


@pytest.mark.parametrize("entry_options", [_stored("Ola", "set")])
async def test_a_confirmed_slot_emptied_in_the_queue_is_filled(
    hass: HomeAssistant, entry: MockConfigEntry, transport: FakeTransport, busy: asyncio.Event
) -> None:
    result = await _open_step(hass, entry, "set_pin")
    result = await _submit(hass, result, {"slot": 4, "name": "Kari", "code": SECRET})
    result = await _submit(hass, result, {})
    entry.runtime_data.forget_slot(4)

    busy.set()
    result = await _finish_progress(hass, result)

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert _sent_slots(transport) == [9, 4]


@pytest.mark.parametrize("entry_options", [{"slots": {}, "capabilities": NO_LIMIT}])
@pytest.mark.parametrize(
    ("capabilities", "errors"),
    [
        (FIFTY, {"slot": "invalid_pin_slot"}),
        ({"min_pin_length": 6}, {"code": "invalid_pin"}),
    ],
)
async def test_limits_the_lock_reports_in_the_queue_count_for_set_pin(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    transport: FakeTransport,
    busy: asyncio.Event,
    capabilities: dict[str, Any],
    errors: dict[str, str],
) -> None:
    user_input = {"slot": 60, "name": "Kari", "code": "1234"}
    result = await _open_step(hass, entry, "set_pin")
    result = await _submit(hass, result, user_input)
    entry.runtime_data.lock_capabilities = dict(capabilities)

    busy.set()
    result = await _finish_progress(hass, result)

    assert result["step_id"] == "set_pin"
    assert result["errors"] == errors
    assert _suggested(result) == user_input
    assert _sent_slots(transport) == [9]


def _reserve(hass: HomeAssistant, entry: MockConfigEntry, count: int) -> None:
    hass.config_entries.async_update_entry(entry, options={**entry.options, CONF_RESERVED_SLOTS: count})


RESERVED_ONE = {
    "slots": {"1": {"name": "Kari", "pin": "set"}, "5": {"name": "Ola", "pin": "set"}},
    CONF_RESERVED_SLOTS: 1,
    "capabilities": FIFTY,
}


@pytest.mark.parametrize("entry_options", [RESERVED_ONE])
async def test_a_slot_reserved_in_the_queue_is_not_written_by_set_pin(
    hass: HomeAssistant, entry: MockConfigEntry, transport: FakeTransport, busy: asyncio.Event
) -> None:
    user_input = {"slot": 2, "name": "Nils", "code": SECRET}
    result = await _open_step(hass, entry, "set_pin")
    result = await _submit(hass, result, user_input)
    _reserve(hass, entry, 3)

    busy.set()
    result = await _finish_progress(hass, result)

    assert result["errors"] == {"slot": "invalid_pin_slot"}
    assert result["description_placeholders"]["first"] == "3"
    assert _suggested(result) == user_input
    assert _sent_slots(transport) == [9]


@pytest.mark.parametrize("entry_options", [RESERVED_ONE])
async def test_a_slot_reserved_in_the_queue_is_not_cleared(
    hass: HomeAssistant, entry: MockConfigEntry, transport: FakeTransport, busy: asyncio.Event
) -> None:
    result = await _open_step(hass, entry, "clear_pin")
    result = await _submit(hass, result, {"slot": "1"})
    _reserve(hass, entry, 3)

    busy.set()
    result = await _finish_progress(hass, result)

    assert result["step_id"] == "clear_pin"
    assert result["errors"] == {"base": "invalid_pin_slot"}
    assert result["description_placeholders"] == {"first": "3", "last": "999"}
    # Slot 1 is no longer among the choices, so it is not filled in either.
    assert set(_slot_choices(result)) == {"5", "9"}
    assert _suggested(result) == {}
    assert _sent_slots(transport) == [9]


@pytest.mark.parametrize("queued", [True, False])
@pytest.mark.parametrize("entry_options", [_stored("Kari", "set")])
async def test_clear_pin_leaves_a_new_user_alone(
    hass: HomeAssistant, entry: MockConfigEntry, transport: FakeTransport, busy: asyncio.Event, queued: bool
) -> None:
    """Whether the slot changes under the open form or in the queue."""
    result = await _open_step(hass, entry, "clear_pin")
    if queued:
        result = await _submit(hass, result, {"slot": "4"})
    await entry.runtime_data.set_slot_name(4, "Nils")
    if not queued:
        result = await _submit(hass, result, {"slot": "4"})

    busy.set()
    result = await _finish_progress(hass, result)

    assert result["step_id"] == "clear_pin"
    assert result["errors"] == {"base": "slot_changed"}
    assert _slot_choices(result)["4"] == "Slot 4: Nils (PIN active)"
    assert _suggested(result) == {"slot": "4"}
    assert _sent_slots(transport) == [9]

    # The gate is open, so the write is done within the submit.
    result = await _submit(hass, result, {"slot": "4"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert transport.sent[1:] == [(CLEAR_PIN_COMMAND, {"user_id": 4})]


@pytest.mark.parametrize("queued", [True, False])
@pytest.mark.parametrize("entry_options", [_stored("Kari", "unknown")])
async def test_clear_pin_goes_on_after_an_unlock(
    hass: HomeAssistant, entry: MockConfigEntry, transport: FakeTransport, busy: asyncio.Event, queued: bool
) -> None:
    """The code was used, but it is the same person's."""
    result = await _open_step(hass, entry, "clear_pin")
    if queued:
        result = await _submit(hass, result, {"slot": "4"})
    entry.runtime_data.mark_pin_used(4)
    assert entry.runtime_data.get_slot(4)["pin"] == "used"
    if not queued:
        result = await _submit(hass, result, {"slot": "4"})

    busy.set()
    result = await _finish_progress(hass, result)

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert _sent_slots(transport) == [9, 4]


async def test_a_reload_does_not_let_a_write_jump_the_queue(
    hass: HomeAssistant, entry: MockConfigEntry, transport: FakeTransport
) -> None:
    """The coordinator the reload built waits for the write the old one runs."""
    transport.gate = asyncio.Event()
    first = await _open_step(hass, entry, "set_pin")
    first = await _submit(hass, first, {"slot": 4, "name": "Kari", "code": "1234"})
    await hass.config_entries.async_reload(entry.entry_id)
    entry.runtime_data.transport = transport
    second = await _open_step(hass, entry, "set_pin")
    second = await _submit(hass, second, {"slot": 4, "name": "Ola", "code": SECRET})
    assert _sent_slots(transport) == [4]

    transport.gate.set()
    await _finish_progress(hass, first)
    second = await _finish_progress(hass, second)

    assert second["errors"] == {"base": "slot_changed"}
    assert _sent_slots(transport) == [4]


# -- notifications --

PHONE = "notify.karis_phone"
PHONE_ACTION = "notify.mobile_app_karis_phone"


def _notify_entity(hass: HomeAssistant, entity_id: str, name: str, platform: str = "mobile_app") -> er.RegistryEntry:
    """An entity as its integration leaves it: a registry row and a state."""
    entry = er.async_get(hass).async_get_or_create(
        "notify", platform, entity_id, suggested_object_id=entity_id.removeprefix("notify.")
    )
    hass.states.async_set(entity_id, "unknown", {"friendly_name": name, "supported_features": 1})
    return entry


def _notify_action(hass: HomeAssistant, action: str) -> None:
    async def _handle(call: ServiceCall) -> None:
        return None

    hass.services.async_register(*action.split("."), _handle)


def _channel_choices(result: dict[str, Any]) -> dict[str, str]:
    """The list as shown: {value: label}."""
    selector = next(field for key, field in result["data_schema"].schema.items() if key == "channels")
    return {option["value"]: option["label"] for option in selector.config["options"]}


def _notify_issue(hass: HomeAssistant, entry: MockConfigEntry) -> ir.IssueEntry | None:
    return ir.async_get(hass).async_get_issue(DOMAIN, f"notify_channel_missing_{entry.entry_id}")


async def test_notifications_list_entities_and_actions(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    _notify_entity(hass, "notify.office", "Office", platform="telegram_bot")
    _notify_entity(hass, "notify.family", "family", platform="group")
    for action in ("notify.send_message", "notify.persistent_notification", PHONE_ACTION):
        _notify_action(hass, action)

    result = await _open_step(hass, entry, "notifications")

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] is None or result["errors"] == {}
    # No phone has an entity here, so its action is the way to it.
    assert list(_channel_choices(result).items()) == [
        ("entity:notify.family", "family"),
        ("entity:notify.office", "Office"),
        (f"action:{PHONE_ACTION}", PHONE_ACTION),
        ("action:notify.persistent_notification", "notify.persistent_notification"),
    ]
    assert _suggested(result) == {"channels": [], "users": []}
    assert result["description_placeholders"] == {"no_channels": ""}


async def test_a_phone_with_an_entity_is_listed_once(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    _notify_entity(hass, PHONE, "Kari's phone")
    _notify_action(hass, PHONE_ACTION)
    _notify_action(hass, "notify.notify")

    result = await _open_step(hass, entry, "notifications")

    assert _channel_choices(result) == {f"entity:{PHONE}": "Kari's phone", "action:notify.notify": "notify.notify"}


async def test_a_disabled_phone_entity_leaves_the_actions(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Its action is then the only way to reach that phone."""
    _notify_entity(hass, PHONE, "Kari's phone")
    er.async_get(hass).async_get_or_create(
        "notify", "mobile_app", "ola", disabled_by=er.RegistryEntryDisabler.USER
    )
    _notify_action(hass, "notify.mobile_app_olas_phone")

    result = await _open_step(hass, entry, "notifications")

    assert "action:notify.mobile_app_olas_phone" in _channel_choices(result)


async def test_two_channels_with_one_name_can_be_told_apart(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    _notify_entity(hass, "notify.phone", "Phone")
    _notify_entity(hass, "notify.phone_2", "Phone")

    result = await _open_step(hass, entry, "notifications")

    assert sorted(_channel_choices(result).values()) == ["Phone (notify.phone)", "Phone (notify.phone_2)"]


SLOTS_AND_SETTINGS = {"slots": {"5": {"name": "Kari", "pin": "set", "has_pin": True}}, "reserved_slots": 1}


@pytest.mark.parametrize("entry_options", [SLOTS_AND_SETTINGS])
async def test_notifications_are_saved(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    _notify_entity(hass, PHONE, "Kari's phone")
    _notify_action(hass, "notify.family")
    before = entry.runtime_data
    stored = dict(entry.options)
    assert stored.items() >= SLOTS_AND_SETTINGS.items()
    result = await _open_step(hass, entry, "notifications")

    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {"channels": [f"entity:{PHONE}", "action:notify.family"], "level": "credential"},
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert dict(entry.options) == {
        **stored,
        CONF_NOTIFY: {"entities": [PHONE], "services": ["notify.family"], "level": "credential", "slots": []},
    }
    # Read anew for every event, so nothing has to be set up again.
    assert entry.runtime_data is before

    result = await _open_step(hass, entry, "notifications")
    assert _suggested(result) == {"channels": [f"entity:{PHONE}", "action:notify.family"], "users": []}
    level = next(key for key in result["data_schema"].schema if key == "level")
    assert level.default() == "credential"


def _user_choices(result: dict[str, Any]) -> dict[str, str]:
    selector = next(field for key, field in result["data_schema"].schema.items() if key == "users")
    return {option["value"]: option["label"] for option in selector.config["options"]}


CHILD_AND_PARTNER = {
    "slots": {
        "0": {"name": "", "pin": "used", "has_pin": True},
        "12": {"name": "Ola", "pin": "unknown", "has_pin": None},
        "5": {"name": "Kari", "pin": "set", "has_pin": True},
    }
}


@pytest.mark.parametrize("entry_options", [CHILD_AND_PARTNER])
async def test_users_to_be_told_about_are_saved_and_emptied(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    _notify_entity(hass, PHONE, "Kari's phone")
    channels = [f"entity:{PHONE}"]
    result = await _open_step(hass, entry, "notifications")
    assert list(_user_choices(result).items()) == [("0", "Master"), ("5", "Slot 5: Kari"), ("12", "Slot 12: Ola")]

    await hass.config_entries.options.async_configure(
        result["flow_id"], {"channels": channels, "level": "unlock", "users": ["12", "5"]}
    )
    assert entry.options[CONF_NOTIFY]["slots"] == [5, 12]

    result = await _open_step(hass, entry, "notifications")
    assert _suggested(result)["users"] == ["5", "12"]
    # The frontend leaves out a field that has been emptied.
    await hass.config_entries.options.async_configure(result["flow_id"], {"channels": channels, "level": "unlock"})
    assert entry.options[CONF_NOTIFY]["slots"] == []


@pytest.mark.parametrize("entry_options", [CHILD_AND_PARTNER])
async def test_a_forgotten_user_stays_chosen(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Dropped from the list, it would leave the choice empty, which is everyone."""
    result = await _open_step(hass, entry, "notifications")
    await hass.config_entries.options.async_configure(result["flow_id"], {"level": "unlock", "users": ["12"]})
    entry.runtime_data.forget_slot(12)

    result = await _open_step(hass, entry, "notifications")

    assert _user_choices(result)["12"] == "Slot 12"
    assert _suggested(result)["users"] == ["12"]


async def test_every_unlock_is_the_level_to_start_from(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    _notify_entity(hass, PHONE, "Kari's phone")
    result = await _open_step(hass, entry, "notifications")

    await hass.config_entries.options.async_configure(result["flow_id"], {"channels": [f"entity:{PHONE}"]})

    assert entry.options[CONF_NOTIFY]["level"] == "unlock"


STORED_CHANNELS = {
    "slots": {},
    "notify": {"entities": [PHONE, "notify.gone"], "services": [PHONE_ACTION], "level": "unlock"},
}


@pytest.mark.parametrize("entry_options", [STORED_CHANNELS])
@pytest.mark.parametrize("submitted", [{"channels": []}, {}], ids=["emptied", "left_out"])
async def test_emptying_the_list_turns_it_off(
    hass: HomeAssistant, entry: MockConfigEntry, submitted: dict[str, Any]
) -> None:
    _notify_entity(hass, PHONE, "Kari's phone")
    result = await _open_step(hass, entry, "notifications")
    assert _suggested(result)["channels"] == [f"entity:{PHONE}"]

    await hass.config_entries.options.async_configure(result["flow_id"], {**submitted, "level": "unlock"})

    assert entry.options[CONF_NOTIFY] == {"entities": [], "services": [], "level": "unlock", "slots": []}


@pytest.mark.parametrize("entry_options", [STORED_CHANNELS])
async def test_saving_drops_what_is_gone_and_the_issue_with_it(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    _notify_entity(hass, PHONE, "Kari's phone")
    # Chosen before phones got entities. It still works, so it stays listed.
    _notify_action(hass, PHONE_ACTION)
    await hass.async_block_till_done()
    assert _notify_issue(hass, entry).translation_placeholders["channels"] == "notify.gone"

    result = await _open_step(hass, entry, "notifications")
    suggested = _suggested(result)["channels"]
    assert suggested == [f"entity:{PHONE}", f"action:{PHONE_ACTION}"]
    await hass.config_entries.options.async_configure(
        result["flow_id"], {"channels": suggested, "level": "unlock"}
    )

    assert entry.options[CONF_NOTIFY] == {"entities": [PHONE], "services": [PHONE_ACTION], "level": "unlock", "slots": []}
    assert _notify_issue(hass, entry) is None


@pytest.mark.parametrize("language", ["en", "nb"])
async def test_an_empty_list_says_why(hass: HomeAssistant, entry: MockConfigEntry, language: str) -> None:
    hass.config.language = language

    result = await _open_step(hass, entry, "notifications")

    assert result["type"] is FlowResultType.FORM
    assert _channel_choices(result) == {}
    text = result["description_placeholders"]["no_channels"]
    assert text.startswith({"en": "The list is empty", "nb": "Listen er tom"}[language])

    result = await hass.config_entries.options.async_configure(result["flow_id"], {"level": "unlock"})
    assert result["type"] is FlowResultType.CREATE_ENTRY


@pytest.mark.parametrize("language", ["en", "nb", "sv", "da"])
async def test_the_levels_are_translated(hass: HomeAssistant, language: str) -> None:
    strings = await async_get_translations(hass, language, "selector", [DOMAIN])
    english = await async_get_translations(hass, "en", "selector", [DOMAIN])
    for level in ("credential", "unlock", "unlock_and_lock"):
        key = f"component.{DOMAIN}.selector.notify_level.options.{level}"
        # A missing translation comes back in English.
        assert (strings[key] == english[key]) is (language == "en")
