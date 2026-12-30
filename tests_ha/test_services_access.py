"""Who may use the four actions, against Home Assistant's own users.

The code on a lock is an administrator's business. A call made for a user
carries that user's id in its context, a script the user starts included. An
automation runs in a context of its own, without a user, whoever set off its
trigger.
"""

from __future__ import annotations

from copy import deepcopy

import pytest
from homeassistant.auth.const import GROUP_ID_ADMIN, GROUP_ID_READ_ONLY, GROUP_ID_USER
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import Unauthorized, UnknownUser
from homeassistant.setup import async_setup_component

from custom_components.onesti_lock.const import CONF_IEEE, DOMAIN
from tests_ha.conftest import LOCK_IEEE
from tests_ha.plugin import MockConfigEntry

SET_PIN = 0x0005
CLEAR_PIN = 0x0007
SLOTS = {"5": {"name": "Kari", "pin": "set", "has_pin": True}}

# Each action: a valid call, the commands it sends and the slot afterwards.
ACTIONS = {
    "set_pin": ({"slot": 5, "name": "Ola", "code": "4826"}, [SET_PIN], {"name": "Ola", "pin": "set", "has_pin": True}),
    "clear_pin": ({"slot": 5}, [CLEAR_PIN], {"name": "Kari", "pin": "cleared", "has_pin": False}),
    "set_name": ({"slot": 5, "name": "Ola"}, [], {"name": "Ola", "pin": "set", "has_pin": True}),
    "clear_slot": ({"slot": 5}, [CLEAR_PIN], {"name": "", "pin": "unknown", "has_pin": False}),
}


@pytest.fixture
async def entry(hass: HomeAssistant, mock_zha) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=2,
        unique_id=LOCK_IEEE,
        data={CONF_IEEE: LOCK_IEEE},
        options={"slots": deepcopy(SLOTS)},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def _context(hass: HomeAssistant, group: str) -> Context:
    # The first user in an empty store is the owner, who is always an
    # administrator, so somebody else has to be first.
    await hass.auth.async_create_user("Owner", group_ids=[GROUP_ID_ADMIN])
    user = await hass.auth.async_create_user("Test", group_ids=[group])
    assert user.is_admin is (group == GROUP_ID_ADMIN)
    return Context(user_id=user.id)


async def _call(hass: HomeAssistant, action: str, context: Context | None) -> None:
    await hass.services.async_call(DOMAIN, action, ACTIONS[action][0], blocking=True, context=context)
    await hass.async_block_till_done()


def _assert_done(action: str, entry: MockConfigEntry, zha_commands: list[dict]) -> None:
    _, commands, slot = ACTIONS[action]
    assert [sent["command"] for sent in zha_commands] == commands
    assert entry.runtime_data.get_slot(5) == slot


@pytest.mark.parametrize("group", [GROUP_ID_USER, GROUP_ID_READ_ONLY])
@pytest.mark.parametrize("action", ACTIONS)
async def test_other_users_are_refused(hass: HomeAssistant, entry, zha_commands, action: str, group: str) -> None:
    context = await _context(hass, group)
    options = deepcopy(dict(entry.options))
    states = {state.entity_id: state.as_dict() for state in hass.states.async_all()}

    with pytest.raises(Unauthorized):
        await _call(hass, action, context)

    await hass.async_block_till_done()
    assert zha_commands == []
    assert dict(entry.options) == options
    assert {state.entity_id: state.as_dict() for state in hass.states.async_all()} == states


@pytest.mark.parametrize("action", ACTIONS)
async def test_a_user_that_is_gone_is_refused(hass: HomeAssistant, entry, zha_commands, action: str) -> None:
    with pytest.raises(UnknownUser):
        await _call(hass, action, Context(user_id="deleted"))
    assert zha_commands == []
    assert entry.options["slots"] == SLOTS


@pytest.mark.parametrize("action", ACTIONS)
async def test_an_administrator_gets_through(hass: HomeAssistant, entry, zha_commands, action: str) -> None:
    await _call(hass, action, await _context(hass, GROUP_ID_ADMIN))
    _assert_done(action, entry, zha_commands)


@pytest.mark.parametrize("action", ACTIONS)
async def test_a_call_without_a_user_gets_through(hass: HomeAssistant, entry, zha_commands, action: str) -> None:
    await _call(hass, action, None)
    _assert_done(action, entry, zha_commands)


@pytest.fixture
def own_config_dir(hass: HomeAssistant, entry, tmp_path) -> None:
    """script and automation write their stock blueprints to the config directory."""
    hass.config.config_dir = str(tmp_path)


@pytest.mark.usefixtures("own_config_dir")
@pytest.mark.parametrize("group", [GROUP_ID_USER, GROUP_ID_ADMIN])
async def test_a_script_runs_as_the_user_who_starts_it(hass: HomeAssistant, entry, zha_commands, group: str) -> None:
    step = {"action": f"{DOMAIN}.set_pin", "data": ACTIONS["set_pin"][0]}
    assert await async_setup_component(hass, "script", {"script": {"guest": {"sequence": [step]}}})
    context = await _context(hass, group)

    if group == GROUP_ID_ADMIN:
        await hass.services.async_call("script", "guest", {}, blocking=True, context=context)
        _assert_done("set_pin", entry, zha_commands)
        return
    with pytest.raises(Unauthorized):
        await hass.services.async_call("script", "guest", {}, blocking=True, context=context)
    assert zha_commands == []
    assert entry.options["slots"] == SLOTS


@pytest.mark.usefixtures("own_config_dir")
@pytest.mark.parametrize("through_a_script", [False, True])
async def test_an_automation_runs_for_any_user(
    hass: HomeAssistant, entry, zha_commands, through_a_script: bool
) -> None:
    """The way out the changelog gives: the user presses a helper, an automation does the rest."""
    step = {"action": f"{DOMAIN}.set_pin", "data": ACTIONS["set_pin"][0]}
    assert await async_setup_component(hass, "script", {"script": {"guest": {"sequence": [step]}}})
    assert await async_setup_component(hass, "input_button", {"input_button": {"guest": {}}})
    automation = {
        "alias": "guest",
        "triggers": [{"trigger": "state", "entity_id": "input_button.guest"}],
        "actions": [{"action": "script.guest"} if through_a_script else step],
    }
    assert await async_setup_component(hass, "automation", {"automation": automation})
    await hass.async_block_till_done()

    await hass.services.async_call(
        "input_button",
        "press",
        {"entity_id": "input_button.guest"},
        blocking=True,
        context=await _context(hass, GROUP_ID_USER),
    )
    await hass.async_block_till_done()
    _assert_done("set_pin", entry, zha_commands)
