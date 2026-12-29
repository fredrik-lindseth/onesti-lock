"""What to notify about and with which words, without Home Assistant."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from .conftest import COMPONENT_DIR, load_component_module
from .test_component_boundaries import FORBIDDEN_ROOTS, _module_level_imports

rules = load_component_module("notify_rules")
events = load_component_module("events")

DEFAULT = rules.NotifySettings((), (), "unlock")


class _Names:
    def get_slot_name(self, slot: int) -> str:
        return f"User {slot}"


def _event(value: int) -> tuple[dict, bool]:
    decoded = events.decode_operation_event(_Names(), value)
    return decoded, events.is_system_lock(decoded)


def test_the_rules_load_without_home_assistant() -> None:
    imports = _module_level_imports(Path(COMPONENT_DIR) / "notify_rules.py")
    assert imports
    assert not [root for _, root in imports if root in FORBIDDEN_ROOTS]


# -- The stored settings --


def test_the_stored_settings_are_read_back() -> None:
    stored = {"entities": ["notify.phone"], "services": ["notify.phone", "notify.family"], "level": "credential"}

    settings = rules.parse_settings({"slots": {}, "notify": stored})

    assert settings == rules.NotifySettings(("notify.phone",), ("notify.phone", "notify.family"), "credential")
    assert settings.channels == [
        rules.Channel("notify.phone", is_entity=True),
        rules.Channel("notify.phone", is_entity=False),
        rules.Channel("notify.family", is_entity=False),
    ]


@pytest.mark.parametrize(
    "options",
    [
        {},
        {"notify": None},
        {"notify": "notify.phone"},
        {"notify": {}},
        {"notify": {"entities": "notify.phone", "services": None, "level": 2}},
        {"notify": {"entities": [None, 3, "", "phone", "light.hall", "notify."], "services": {}}},
    ],
)
def test_anything_unusable_means_off(options: dict) -> None:
    settings = rules.parse_settings(options)
    assert settings == DEFAULT
    assert settings.channels == []


def test_an_unknown_level_does_not_silence_the_lock() -> None:
    settings = rules.parse_settings({"notify": {"entities": ["notify.phone"], "level": "from_a_newer_release"}})
    assert settings.level == "unlock"
    assert len(settings.channels) == 1


def test_a_channel_stored_twice_is_one_channel() -> None:
    settings = rules.parse_settings({"notify": {"entities": ["notify.phone", "notify.phone"]}})
    assert len(settings.channels) == 1


def test_what_is_stored_is_what_is_read() -> None:
    channels = [
        rules.Channel("notify.phone", is_entity=True),
        rules.Channel("notify.phone", is_entity=False),
        rules.Channel("notify.family", is_entity=False),
    ]

    stored = rules.stored_settings(channels, "credential")

    assert stored == {
        "entities": ["notify.phone"],
        "services": ["notify.phone", "notify.family"],
        "level": "credential",
    }
    assert rules.parse_settings({"notify": stored}).channels == channels


def test_a_key_tells_an_entity_from_an_action_with_the_same_name() -> None:
    entity = rules.Channel("notify.phone", is_entity=True)
    action = rules.Channel("notify.phone", is_entity=False)

    assert entity.key != action.key
    assert [rules.Channel.from_key(channel.key) for channel in (entity, action)] == [entity, action]


# -- Which events --


@pytest.mark.parametrize(
    ("value", "levels"),
    [
        pytest.param(0x02020005, {"credential", "unlock", "unlock_and_lock"}, id="code"),
        pytest.param(0x03020005, {"credential", "unlock", "unlock_and_lock"}, id="finger"),
        pytest.param(0x04020005, {"credential", "unlock", "unlock_and_lock"}, id="card"),
        # Slot 0 from the keypad is the master code, a person and not nobody.
        pytest.param(0x02020000, {"credential", "unlock", "unlock_and_lock"}, id="master"),
        pytest.param(0x00020000, {"unlock", "unlock_and_lock"}, id="zigbee_unlock"),
        pytest.param(0x05020000, {"unlock", "unlock_and_lock"}, id="unattributed_unlock"),
        # Never seen from a lock, but an open door is news whatever opened it.
        pytest.param(0x0A020000, {"unlock", "unlock_and_lock"}, id="auto_unlock"),
        pytest.param(0x02010005, {"unlock_and_lock"}, id="code_lock"),
        pytest.param(0x00010000, {"unlock_and_lock"}, id="zigbee_lock"),
        pytest.param(0x0A010000, set(), id="auto_lock"),
        pytest.param(0x05010000, set(), id="code_pro_relock"),
        pytest.param(0x02070005, set(), id="unknown_action"),
    ],
)
def test_which_levels_ask_for_an_event(value: int, levels: set[str]) -> None:
    decoded, system_lock = _event(value)
    asked = {
        level
        for level in ("credential", "unlock", "unlock_and_lock")
        if rules.should_notify(level, decoded, system_lock=system_lock)
    }
    assert asked == levels


# -- The words --


def test_the_lock_is_the_title() -> None:
    message = rules.build_message({}, "Front door", "kari McKay unlocked with code", takes_title=True)
    assert message == {"title": "Front door", "message": "Kari McKay unlocked with code"}


def test_the_lock_is_in_the_message_without_a_title() -> None:
    strings = {"notification_with_lock": "{lock} / {activity}"}
    # Braces in a name are the user's own, not a placeholder.
    message = rules.build_message(strings, "Door {1}", "kari unlocked with code", takes_title=False)
    assert message == {"message": "Door {1} / Kari unlocked with code"}


@pytest.mark.parametrize("language", ["en", "nb", "sv", "da"])
def test_the_template_is_in_every_language(language: str) -> None:
    text = (Path(COMPONENT_DIR) / "translations" / f"{language}.json").read_text(encoding="utf-8")
    message = rules.build_message(json.loads(text)["common"], "Front door", "x", takes_title=False)
    assert json.loads(text)["common"]["notification_with_lock"]
    assert message == {"message": "Front door: X"}
