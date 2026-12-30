"""A PIN operation reaches the lock and the user it was meant for, or nobody.

A dialog can stand open for days, and a command can wait a long while for a
sleeping lock. Meanwhile the entry can be removed or given another Connect
Module, and the slot another user. These tests run the real transport against
the fake ZHA clusters, so they see which module a command went to.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType, InvalidData
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.translation import async_get_translations

from custom_components.onesti_lock.const import CONF_IEEE, DOMAIN
from custom_components.onesti_lock.pin_rules import LockGoneError
from custom_components.onesti_lock.zha import SEND_DELIVERED, SEND_UNREACHED, SendOutcome, rejected
from tests_ha.conftest import LOCK_IEEE, lock_cluster, make_lock_proxy
from tests_ha.plugin import MockConfigEntry
from tests_ha.test_options_flow import (
    CLEAR_PIN_COMMAND,
    SET_PIN_COMMAND,
    FakeTransport,
    _finish_progress,
    _open_step,
    _submit,
    _suggested,
)
from tests_ha.test_sensor import _setup_entry
from tests_ha.test_smoke import SECOND_LOCK_IEEE, _reconfigure_counting_reloads

GUEST = {"5": {"name": "Guest", "pin": "set", "has_pin": True}}
REFUSED = rejected(CLEAR_PIN_COMMAND, SimpleNamespace(), 1)

# What each step submits when the user goes on.
SUBMIT: dict[str, dict[str, Any]] = {
    "set_pin": {"slot": 5, "name": "Next", "code": "1234"},
    "clear_pin": {"slot": "5"},
    "name_slot": {"slot": 5, "name": "Next"},
    "forget_slot": {"slot": "5"},
    "view_slots": {},
    "notifications": {"level": "unlock"},
    "settings": {"reserved_slots": 1},
}


def _sent(cluster: Any) -> list[tuple[int, int]]:
    return [(sent["command"], sent["params"]["user_id"]) for sent in cluster.commands]


async def _replace_module(hass: HomeAssistant, mock_zha, entry: MockConfigEntry) -> Any:
    """Point the entry at a second module and return that one's cluster.

    Waits for the reload alone, since a write may be held back meanwhile.
    """
    mock_zha.device_proxies[SECOND_LOCK_IEEE] = make_lock_proxy()
    flow = await entry.start_reconfigure_flow(hass)
    await hass.config_entries.flow.async_configure(flow["flow_id"], {"device": SECOND_LOCK_IEEE})
    async with asyncio.timeout(3):
        while getattr(getattr(entry, "runtime_data", None), "ieee", None) != SECOND_LOCK_IEEE:
            await asyncio.sleep(0)
    return lock_cluster(mock_zha, SECOND_LOCK_IEEE)


async def _lose_lock(hass: HomeAssistant, mock_zha, entry: MockConfigEntry) -> None:
    """The lock leaves ZHA, and the entry waits in setup retry."""
    del mock_zha.device_proxies[LOCK_IEEE]
    await hass.config_entries.async_reload(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_RETRY


@pytest.fixture
def held(mock_zha):
    """Commands to the first module get no answer before the event is set."""
    cluster = lock_cluster(mock_zha)
    gate = asyncio.Event()
    command = cluster.command

    async def held_command(*args: Any, **params: Any) -> Any:
        answer = await command(*args, **params)
        await gate.wait()
        return answer

    with patch.object(cluster, "command", held_command):
        yield gate


# -- A dialog and its module --


@pytest.mark.parametrize("step", SUBMIT)
@pytest.mark.parametrize(
    ("change", "reason"),
    [("replaced", "lock_gone"), ("removed", "lock_gone"), ("missing", "lock_not_loaded")],
)
async def test_an_open_dialog_ends_when_its_lock_is_gone(
    hass: HomeAssistant, mock_zha, step: str, change: str, reason: str
) -> None:
    entry = await _setup_entry(hass, slots=GUEST)
    clusters = [lock_cluster(mock_zha)]
    result = await _open_step(hass, entry, step)
    if change == "replaced":
        clusters.append(await _replace_module(hass, mock_zha, entry))
    elif change == "removed":
        await hass.config_entries.async_remove(entry.entry_id)
    else:
        await _lose_lock(hass, mock_zha, entry)
    stored = dict(entry.options)

    result = await _submit(hass, result, SUBMIT[step])

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == reason
    assert [_sent(cluster) for cluster in clusters] == [[]] * len(clusters)
    assert dict(entry.options) == stored
    if change == "missing":
        await hass.config_entries.async_unload(entry.entry_id)


async def test_a_confirmation_ends_when_its_lock_is_gone(hass: HomeAssistant, mock_zha) -> None:
    entry = await _setup_entry(hass, slots=GUEST)
    result = await _open_step(hass, entry, "set_pin")
    result = await _submit(hass, result, SUBMIT["set_pin"])
    assert result["step_id"] == "set_pin_confirm"
    replacement = await _replace_module(hass, mock_zha, entry)

    result = await _submit(hass, result, {})

    assert result["reason"] == "lock_gone"
    assert _sent(replacement) == []


@pytest.mark.parametrize("step", ["set_pin", "clear_pin"])
@pytest.mark.parametrize("change", ["replaced", "removed"])
@pytest.mark.parametrize("queued", [True, False])
async def test_a_dialog_says_what_became_of_its_command(
    hass: HomeAssistant,
    mock_zha,
    held: asyncio.Event,
    caplog: pytest.LogCaptureFixture,
    step: str,
    change: str,
    queued: bool,
) -> None:
    """Still waiting, or already on its way to the module that is gone."""
    entry = await _setup_entry(hass, slots=GUEST)
    original = lock_cluster(mock_zha)
    first = hass.async_create_task(entry.runtime_data.set_pin(9, "Per", "2222")) if queued else None
    result = await _open_step(hass, entry, step)
    result = await _submit(hass, result, SUBMIT[step])
    if step == "set_pin":
        result = await _submit(hass, result, {})
    assert result["type"] is FlowResultType.SHOW_PROGRESS
    sent = _sent(original)
    assert len(sent) == 1

    replacement = None
    if change == "replaced":
        replacement = await _replace_module(hass, mock_zha, entry)
    else:
        await hass.config_entries.async_remove(entry.entry_id)
    held.set()
    if first:
        with pytest.raises(LockGoneError):
            await first
    result = await _finish_progress(hass, result)

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == ("lock_gone" if queued else "lock_gone_sent")
    assert _sent(original) == sent
    assert replacement is None or _sent(replacement) == []
    # Neither the new module's entry nor the old one's says that a code was
    # set or cleared.
    assert entry.options["slots"] == GUEST
    assert "1234" not in caplog.text


@pytest.mark.parametrize("change", ["replaced", "removed"])
async def test_closing_a_dialog_whose_lock_is_gone(
    hass: HomeAssistant, mock_zha, held: asyncio.Event, caplog: pytest.LogCaptureFixture, change: str
) -> None:
    caplog.set_level(logging.INFO)
    entry = await _setup_entry(hass, slots=GUEST)
    result = await _open_step(hass, entry, "clear_pin")
    result = await _submit(hass, result, {"slot": "5"})
    if change == "replaced":
        await _replace_module(hass, mock_zha, entry)
    else:
        await hass.config_entries.async_remove(entry.entry_id)

    hass.config_entries.options.async_abort(result["flow_id"])
    assert f"Options dialog for {entry.entry_id} closed" in caplog.text
    held.set()
    await hass.async_block_till_done()

    assert "after the command was sent to it" in caplog.text


# -- A command that waits --

OPERATIONS: dict[str, Callable[[Any], Any]] = {
    "set_pin": lambda coordinator: coordinator.set_pin(7, "Visitor", "5678"),
    "clear_pin": lambda coordinator: coordinator.clear_pin(5),
    "clear_slot": lambda coordinator: coordinator.clear_slot(5),
}


@pytest.mark.parametrize("operation", OPERATIONS)
@pytest.mark.parametrize("change", ["replaced", "removed"])
async def test_a_waiting_command_is_not_sent_without_its_lock(
    hass: HomeAssistant, mock_zha, held: asyncio.Event, operation: str, change: str
) -> None:
    entry = await _setup_entry(hass, slots=GUEST)
    original = lock_cluster(mock_zha)
    coordinator = entry.runtime_data
    first = hass.async_create_task(coordinator.set_pin(6, "Temporary", "1234"))
    waiting = hass.async_create_task(OPERATIONS[operation](coordinator))
    if change == "replaced":
        await _replace_module(hass, mock_zha, entry)
    else:
        await hass.config_entries.async_remove(entry.entry_id)
    held.set()

    with pytest.raises(LockGoneError) as on_its_way:
        await first
    with pytest.raises(LockGoneError) as not_sent:
        await waiting

    assert on_its_way.value.sent
    assert not not_sent.value.sent
    assert _sent(original) == [(SET_PIN_COMMAND, 6)]
    assert entry.options["slots"] == GUEST


async def test_a_waiting_command_goes_on_through_a_reload(
    hass: HomeAssistant, mock_zha, held: asyncio.Event
) -> None:
    entry = await _setup_entry(hass, slots=GUEST)
    coordinator = entry.runtime_data
    first = hass.async_create_task(coordinator.set_pin(6, "Temporary", "1234"))
    waiting = hass.async_create_task(coordinator.clear_pin(5))
    await hass.config_entries.async_reload(entry.entry_id)
    held.set()

    assert (await first).delivered
    assert (await waiting).delivered

    assert _sent(lock_cluster(mock_zha)) == [(SET_PIN_COMMAND, 6), (CLEAR_PIN_COMMAND, 5)]
    assert entry.runtime_data.get_slot(5)["pin"] == "cleared"
    assert entry.runtime_data.get_slot(6)["pin"] == "set"


async def test_the_module_in_use_in_another_case_is_the_same_one(
    hass: HomeAssistant, mock_zha, held: asyncio.Event
) -> None:
    entry = await _setup_entry(hass, slots=GUEST)
    write = hass.async_create_task(entry.runtime_data.clear_pin(5))
    hass.config_entries.async_update_entry(entry, data={**entry.data, CONF_IEEE: LOCK_IEEE.upper()})
    held.set()
    assert (await write).delivered


# -- A slot that is handed on --


async def _reuse_slot(entry: MockConfigEntry, name: str) -> None:
    await entry.runtime_data.clear_slot(5)
    await entry.runtime_data.set_pin(5, name, "5678")


@pytest.mark.parametrize("step", ["set_pin", "clear_pin", "forget_slot"])
@pytest.mark.parametrize("name", ["", "Guest"])
@pytest.mark.parametrize("reload", [True, False])
async def test_an_old_dialog_leaves_the_next_guest_alone(
    hass: HomeAssistant, mock_zha, step: str, name: str, reload: bool
) -> None:
    """The slot looks just as it did, but the code is someone else's."""
    entry = await _setup_entry(hass, slots={"5": {**GUEST["5"], "name": name}})
    result = await _open_step(hass, entry, step)
    if step == "set_pin":
        result = await _submit(hass, result, SUBMIT[step])
    shown = entry.runtime_data.get_slot(5)
    await _reuse_slot(entry, name)
    assert entry.runtime_data.get_slot(5) == shown
    if reload:
        await hass.config_entries.async_reload(entry.entry_id)

    result = await _submit(hass, result, {} if step == "set_pin" else SUBMIT[step])
    if result["type"] is FlowResultType.SHOW_PROGRESS:
        result = await _finish_progress(hass, result)

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "slot_changed"}
    assert _sent(lock_cluster(mock_zha)) == [(CLEAR_PIN_COMMAND, 5), (SET_PIN_COMMAND, 5)]
    assert entry.runtime_data.get_slot(5) == shown


async def test_only_one_of_two_confirmed_replacements_is_sent(
    hass: HomeAssistant, mock_zha, held: asyncio.Event
) -> None:
    """Both saw the same slot, and the first leaves it looking as it was."""
    entry = await _setup_entry(hass, slots=GUEST)
    dialogs = []
    for code in ("1234", "5678"):
        result = await _open_step(hass, entry, "set_pin")
        result = await _submit(hass, result, {"slot": 5, "name": "Guest", "code": code})
        assert result["step_id"] == "set_pin_confirm"
        dialogs.append(await _submit(hass, result, {}))
    held.set()

    first, second = [await _finish_progress(hass, dialog) for dialog in dialogs]

    assert first["type"] is FlowResultType.CREATE_ENTRY
    assert second["errors"] == {"base": "slot_changed"}
    assert _sent(lock_cluster(mock_zha)) == [(SET_PIN_COMMAND, 5)]


@pytest.mark.parametrize(
    ("names", "refused"), [(["Ola", "Guest"], True), (["Guest"], False)], ids=["there_and_back", "same_name"]
)
async def test_a_renamed_slot_may_have_another_user(
    hass: HomeAssistant, mock_zha, names: list[str], refused: bool
) -> None:
    entry = await _setup_entry(hass, slots=GUEST)
    result = await _open_step(hass, entry, "forget_slot")
    for name in names:
        await entry.runtime_data.set_slot_name(5, name)

    result = await _submit(hass, result, {"slot": "5"})

    assert (result["type"] is FlowResultType.FORM) is refused
    assert ("5" in entry.options["slots"]) is refused


@pytest.mark.parametrize(
    ("outcome", "refused"), [(SEND_UNREACHED, True), (REFUSED, False)], ids=["unreached", "rejected"]
)
async def test_a_command_the_lock_may_have_taken_counts(
    hass: HomeAssistant, mock_zha, outcome: SendOutcome, refused: bool
) -> None:
    """Without an answer the slot may have a new code. After a refusal it has not."""
    entry = await _setup_entry(hass, slots=GUEST)
    transport = FakeTransport()
    entry.runtime_data.transport = transport
    result = await _open_step(hass, entry, "forget_slot")
    transport.result = outcome
    await entry.runtime_data.set_pin(5, "Guest", "5678")

    result = await _submit(hass, result, {"slot": "5"})

    assert (result.get("errors") == {"base": "slot_changed"}) is refused


# -- A failed clear with no form to show it in --


@pytest.mark.parametrize(
    ("outcome", "reason", "placeholders"),
    [
        (SEND_UNREACHED, "lock_unreachable", {}),
        (REFUSED, "lock_rejected", {"status": "1"}),
        (RuntimeError("odd"), "unknown", {}),
    ],
    ids=["unreached", "rejected", "unexpected"],
)
@pytest.mark.parametrize("change", ["forgotten", "reserved", "missing"])
async def test_a_failed_clear_is_told_when_the_list_is_gone(
    hass: HomeAssistant,
    mock_zha,
    change: str,
    outcome: SendOutcome | BaseException,
    reason: str,
    placeholders: dict[str, str],
) -> None:
    entry = await _setup_entry(hass, slots={"1": GUEST["5"]}, reserved_slots=1)
    transport = FakeTransport()
    transport.gate = asyncio.Event()
    transport.result = outcome
    entry.runtime_data.transport = transport
    result = await _open_step(hass, entry, "clear_pin")
    result = await _submit(hass, result, {"slot": "1"})
    assert len(transport.sent) == 1
    if change == "forgotten":
        entry.runtime_data.forget_slot(1)
    elif change == "reserved":
        hass.config_entries.async_update_entry(entry, options={**entry.options, "reserved_slots": 3})
    else:
        await _lose_lock(hass, mock_zha, entry)
    transport.gate.set()

    result = await _finish_progress(hass, result)

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == reason
    assert (result["description_placeholders"] or {}) == placeholders
    if change == "missing":
        await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("change", ["forgotten", "reserved"])
@pytest.mark.parametrize("queued", [True, False])
async def test_a_clear_that_was_not_sent_is_told_when_the_list_is_gone(
    hass: HomeAssistant, mock_zha, held: asyncio.Event, change: str, queued: bool
) -> None:
    entry = await _setup_entry(hass, slots={"1": GUEST["5"]}, reserved_slots=1)
    first = hass.async_create_task(entry.runtime_data.clear_pin(9))
    result = await _open_step(hass, entry, "clear_pin")
    if queued:
        result = await _submit(hass, result, {"slot": "1"})
    if change == "forgotten":
        entry.runtime_data.forget_slot(1)
    else:
        hass.config_entries.async_update_entry(entry, options={**entry.options, "reserved_slots": 3})
    if queued:
        held.set()
        result = await _finish_progress(hass, result)
    else:
        result = await _submit(hass, result, {"slot": "1"})
        held.set()
    await first

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == ("invalid_pin_slot" if queued and change == "reserved" else "slot_changed")
    assert _sent(lock_cluster(mock_zha)) == [(CLEAR_PIN_COMMAND, 9)]


async def test_a_failed_set_pin_is_told_when_the_lock_stopped_running(hass: HomeAssistant, mock_zha) -> None:
    entry = await _setup_entry(hass)
    transport = FakeTransport()
    transport.gate = asyncio.Event()
    transport.result = SEND_UNREACHED
    entry.runtime_data.transport = transport
    result = await _open_step(hass, entry, "set_pin")
    result = await _submit(hass, result, SUBMIT["set_pin"])
    await _lose_lock(hass, mock_zha, entry)
    transport.gate.set()

    result = await _finish_progress(hass, result)

    assert result["reason"] == "set_pin_failed"
    await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("language", ["en", "nb", "sv", "da"])
async def test_every_ending_of_a_failed_clear_says_the_code_may_work(hass: HomeAssistant, language: str) -> None:
    texts = await async_get_translations(hass, language, "options", {DOMAIN})
    warning = {
        "en": "may still open the door",
        "nb": "kan fortsatt åpne døren",
        "sv": "kan fortfarande öppna dörren",
        "da": "kan stadig åbne døren",
    }[language]
    for reason in ("lock_unreachable", "lock_rejected", "invalid_pin_slot", "slot_changed", "unknown"):
        assert warning in texts[f"component.{DOMAIN}.options.abort.{reason}"]


# -- Numbers that are not whole --


@pytest.mark.parametrize("slot", [True, 5.9, "five", None])
async def test_set_pin_takes_only_a_whole_slot_number(hass: HomeAssistant, mock_zha, slot: Any) -> None:
    entry = await _setup_entry(hass, reserved_slots=1)
    result = await _open_step(hass, entry, "set_pin")

    result = await _submit(hass, result, {**SUBMIT["set_pin"], "slot": slot})

    assert result["errors"] == {"slot": "invalid_pin_slot"}
    assert _suggested(result)["name"] == "Next"
    assert _sent(lock_cluster(mock_zha)) == []


@pytest.mark.parametrize(
    ("step", "field", "value"),
    [
        ("name_slot", "slot", 5.9),
        ("name_slot", "slot", True),
        ("settings", "reserved_slots", 1.9),
        ("settings", "reserved_slots", True),
    ],
)
async def test_the_other_forms_take_only_whole_numbers(
    hass: HomeAssistant, mock_zha, step: str, field: str, value: Any
) -> None:
    entry = await _setup_entry(hass, slots=GUEST)
    stored = dict(entry.options)
    result = await _open_step(hass, entry, step)
    with pytest.raises(InvalidData):
        await _submit(hass, result, {**SUBMIT[step], field: value})
    assert dict(entry.options) == stored


@pytest.mark.parametrize(("step", "field"), [("name_slot", "slot"), ("settings", "reserved_slots")])
async def test_a_whole_number_is_taken_as_a_float_and_drawn_as_a_number(
    hass: HomeAssistant, mock_zha, step: str, field: str
) -> None:
    entry = await _setup_entry(hass)
    result = await _open_step(hass, entry, step)
    try:
        from probatio import to_field_list as serialize
    except ImportError:
        from voluptuous_serialize import convert as serialize
    fields = {f["name"]: f for f in serialize(result["data_schema"], custom_serializer=cv.custom_serializer)}
    assert fields[field]["type"] == "integer"

    result = await _submit(hass, result, {**SUBMIT[step], field: 2.0})

    assert result["type"] is FlowResultType.CREATE_ENTRY
    if step == "settings":
        assert repr(entry.options["reserved_slots"]) == "2"
    else:
        assert "2" in entry.options["slots"]


# -- What the old module said about its limits --


async def test_a_new_module_is_asked_about_its_limits(hass: HomeAssistant, mock_zha) -> None:
    entry = await _setup_entry(hass)
    assert entry.runtime_data.max_user_slot() == 49
    mock_zha.device_proxies[SECOND_LOCK_IEEE] = make_lock_proxy(model="NimlyCodePRO")
    replacement = lock_cluster(mock_zha, SECOND_LOCK_IEEE)
    replacement.capabilities[0x0012] = 100

    assert await _reconfigure_counting_reloads(hass, entry, SECOND_LOCK_IEEE) == 1
    await hass.async_block_till_done(wait_background_tasks=True)

    assert entry.runtime_data.max_user_slot() == 99
    assert entry.options["capabilities"]["num_pin_users"] == 100


async def test_the_module_in_use_keeps_its_limits(hass: HomeAssistant, mock_zha) -> None:
    entry = await _setup_entry(hass)
    stored = dict(entry.options)
    assert stored["capabilities"]["num_pin_users"] == 50

    await _reconfigure_counting_reloads(hass, entry, LOCK_IEEE)

    assert dict(entry.options) == stored


async def test_a_late_answer_from_the_old_module_is_not_kept(hass: HomeAssistant, mock_zha) -> None:
    entry = await _setup_entry(hass)
    old = entry.runtime_data
    await _replace_module(hass, mock_zha, entry)
    await hass.async_block_till_done(wait_background_tasks=True)
    options = {key: value for key, value in entry.options.items() if key != "capabilities"}
    hass.config_entries.async_update_entry(entry, options=options)
    old.capabilities_final = False

    await old.async_refresh_capabilities()

    assert "capabilities" not in entry.options
    assert not old.capabilities_final


async def test_the_answer_to_a_delivered_write_is_still_kept(hass: HomeAssistant, mock_zha) -> None:
    """The guard above must not stop the ordinary read after a command."""
    entry = await _setup_entry(hass)
    transport = FakeTransport()
    assert transport.result is SEND_DELIVERED
    entry.runtime_data.transport = transport
    entry.runtime_data.capabilities_final = False
    await entry.runtime_data.clear_pin(5)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert entry.options["capabilities"] == {}
