"""Tests for translation file completeness across en/nb/sv/da.

strings.json is the English source and must stay in sync with
translations/en.json. Every file must carry the same keys, the same
placeholders, and every runtime key the Python code looks up.
"""
from __future__ import annotations

import ast
import json
import os
import re

import pytest

FILES = [
    "strings.json",
    "translations/en.json",
    "translations/nb.json",
    "translations/sv.json",
    "translations/da.json",
]
LANGUAGE_FILES = FILES[1:]
EXCEPTION_KEYS = [
    "lock_unreachable",
    "lock_rejected",
    "lock_rejected_duplicate",
    "lock_rejected_memory_full",
    "invalid_slot",
    "invalid_pin",
    "lock_not_found",
    "lock_not_found_ieee",
    "multiple_locks",
]
# localize.py reads its strings from this section. It is "common" because
# hassfest only accepts the top-level keys in HA's strings schema, and
# nothing in HA looks up an integration's "common" keys on its own.
RUNTIME_SECTION = "common"
# What wakes a sleeping lock, as each language says it. Touching the keypad
# only lights it up, which is what this message once told people to do.
WAKES_THE_LOCK = {
    "strings.json": ("turning the knob", "valid code + #"),
    "translations/en.json": ("turning the knob", "valid code + #"),
    "translations/nb.json": ("vri på vrideren", "gyldig kode + #"),
    "translations/sv.json": ("vrida på vredet", "giltig kod + #"),
    "translations/da.json": ("dreje på vrideren", "gyldig kode + #"),
}
PLACEHOLDER_RE = re.compile(r"\{(\w+)\}")
EM_DASH = "—"


def _component_path(*parts):
    return os.path.join(
        os.path.dirname(__file__), "..", "custom_components", "onesti_lock", *parts
    )


def _load(filename):
    with open(_component_path(*filename.split("/")), encoding="utf-8") as f:
        return json.load(f)


def _key_paths(data, prefix=""):
    """Recursively collect all leaf key paths."""
    paths = set()
    for key, value in data.items():
        full = f"{prefix}.{key}" if prefix else key
        if isinstance(value, dict):
            paths.update(_key_paths(value, full))
        else:
            paths.add(full)
    return paths


def _leaves(data, prefix=""):
    """Every string in a file, as (key path, text)."""
    for key, value in data.items():
        path = f"{prefix}.{key}" if prefix else key
        if isinstance(value, dict):
            yield from _leaves(value, path)
        else:
            yield path, value


def _placeholders(text):
    return set(PLACEHOLDER_RE.findall(text))


def _load_const():
    namespace = {}
    with open(_component_path("const.py")) as f:
        exec(f.read(), namespace)
    return namespace


class TestFileStructure:
    """All five files must describe the same set of strings."""

    def test_strings_json_equals_en(self):
        """strings.json is the English source, byte-for-byte in content."""
        assert _load("strings.json") == _load("translations/en.json")

    @pytest.mark.parametrize("filename", LANGUAGE_FILES)
    def test_same_key_paths_as_strings_json(self, filename):
        base = _key_paths(_load("strings.json"))
        other = _key_paths(_load(filename))
        assert base == other, (
            f"Missing in {filename}: {base - other}, extra: {other - base}"
        )

    @pytest.mark.parametrize("filename", FILES)
    def test_has_all_sections(self, filename):
        data = _load(filename)
        for section in ("config", "options", "entity", "exceptions", RUNTIME_SECTION):
            assert section in data, f"{filename} is missing '{section}'"


class TestEntityNames:
    """Entity names go through HA's own translation layer."""

    @pytest.mark.parametrize("filename", FILES)
    def test_slot_name_has_placeholder(self, filename):
        name = _load(filename)["entity"]["sensor"]["slot"]["name"]
        assert "{slot}" in name, f"{filename}: slot name must interpolate {{slot}}"

    @pytest.mark.parametrize("filename", FILES)
    def test_every_pin_status_has_a_name(self, filename):
        """The pin_status attribute, whose values are the PIN_* states."""
        attributes = _load(filename)["entity"]["sensor"]["slot"]["state_attributes"]
        assert set(attributes["pin_status"]["state"]) == set(_load_const()["PIN_STATES"])

    @pytest.mark.parametrize("filename", FILES)
    def test_last_activity_name_is_set(self, filename):
        name = _load(filename)["entity"]["sensor"]["last_activity"]["name"]
        assert name.strip()


class TestFormFields:
    """The quality scale's config-flow rule: every form field is explained."""

    @pytest.mark.parametrize("filename", FILES)
    @pytest.mark.parametrize("section", ["config", "options"])
    def test_every_field_has_a_description(self, filename, section):
        steps = _load(filename)[section]["step"]
        assert any("data" in step for step in steps.values())
        for name, step in steps.items():
            described = step.get("data_description", {})
            assert set(described) == set(step.get("data", {})), (
                f"{filename} {section}.step.{name}: data and data_description name different fields"
            )
            assert all(text.strip() for text in described.values()), f"{filename} {section}.step.{name}"

    @pytest.mark.parametrize("filename", LANGUAGE_FILES)
    @pytest.mark.parametrize("section", ["config", "options"])
    def test_placeholders_match_across_files(self, filename, section):
        steps = _load(filename)[section]["step"]
        for name, step in _load("strings.json")[section]["step"].items():
            for field, text in step.get("data_description", {}).items():
                actual = _placeholders(steps[name]["data_description"][field])
                assert actual == _placeholders(text), f"{filename} {section}.step.{name}.{field}"


class TestNotifications:
    """The notifications form, and the repair issue that sends people there."""

    @pytest.mark.parametrize("filename", FILES)
    def test_every_level_has_a_name(self, filename):
        options = _load(filename)["selector"]["notify_level"]["options"]
        assert set(options) == set(_load_const()["NOTIFY_LEVELS"])
        assert len(set(options.values())) == len(options)

    @pytest.mark.parametrize("filename", FILES)
    def test_the_form_can_say_that_the_list_is_empty(self, filename):
        step = _load(filename)["options"]["step"]["notifications"]
        assert _placeholders(step["description"]) == {"no_channels"}

    @pytest.mark.parametrize("filename", FILES)
    def test_the_repair_issue_names_the_menu_entry(self, filename):
        data = _load(filename)
        entry = data["options"]["step"]["init"]["menu_options"]["notifications"]
        # The title and the sentence before use the word too, so the name is
        # looked for where it stands as the place to go.
        way_there = data["issues"]["notify_channel_missing"]["description"].partition("Onesti Lock")[2]
        assert entry in way_there

    @pytest.mark.parametrize("filename", LANGUAGE_FILES[1:])
    def test_the_texts_are_translated(self, filename):
        def texts(data):
            step = data["options"]["step"]["notifications"]
            return [
                step["title"],
                step["description"],
                *step["data"].values(),
                *step["data_description"].values(),
                *data["selector"]["notify_level"]["options"].values(),
                data["common"]["notify_no_channels"],
            ]

        same = [text for text in texts(_load(filename)) if text in texts(_load("strings.json"))]
        assert not same, f"{filename} still has the English {same}"


class TestSetPin:
    """The form has no list to pick from, so the text has to say what is known."""

    @pytest.mark.parametrize("filename", FILES)
    def test_the_form_shows_the_slots_and_the_range(self, filename):
        step = _load(filename)["options"]["step"]["set_pin"]
        assert _placeholders(step["description"]) == {"known_slots", "capacity_unknown"}
        assert _placeholders(step["data_description"]["slot"]) == {"first", "last"}

    @pytest.mark.parametrize("filename", FILES)
    def test_the_known_slots_are_given_with_the_range(self, filename):
        """Slots above the range can be known too, so neither text may cover them."""
        runtime = _load(filename)[RUNTIME_SECTION]
        assert _placeholders(runtime["slots_known"]) == {"first", "last", "slots"}
        assert _placeholders(runtime["slots_none_known_in_range"]) == {"first", "last"}

    @pytest.mark.parametrize("filename", FILES)
    def test_the_confirmation_shows_only_the_slot(self, filename):
        step = _load(filename)["options"]["step"]["set_pin_confirm"]
        assert _placeholders(step["title"] + step["description"]) == {"slot_status"}

    @pytest.mark.parametrize("filename", FILES)
    def test_a_refused_slot_names_the_range(self, filename):
        message = _load(filename)["options"]["error"]["invalid_pin_slot"]
        assert _placeholders(message) == {"first", "last"}


class TestOptionsMenu:
    """Notifications are behind the same menu as the PIN codes."""

    @pytest.mark.parametrize("filename", FILES)
    def test_the_menu_is_named_for_all_it_holds(self, filename):
        options = _load(filename)["options"]
        entry = options["step"]["init"]["menu_options"]["notifications"].casefold()
        assert entry in options["step"]["init"]["title"].casefold()
        assert entry in options["abort"]["lock_not_loaded"].casefold()


class TestZigbeeNames:
    """Few people know what ZHA is, so the first mention has the full name."""

    @pytest.mark.parametrize("filename", FILES)
    def test_zha_is_spelled_out_first(self, filename):
        data = _load(filename)
        # The action fields are for scripts, and may be terse.
        texts = {
            path: value
            for path, value in _leaves(data)
            if not path.startswith("services.") and "ZHA" in value
        }
        assert texts, "no text names ZHA, so this checks nothing"
        unexplained = [
            path for path, value in texts.items() if "ZHA" in value.partition("Zigbee Home Automation (ZHA)")[0]
        ]
        assert not unexplained, f"{filename} says ZHA with no explanation in {unexplained}"


class TestExceptions:
    """Service errors are translated by HA from the exceptions section."""

    @pytest.mark.parametrize("filename", FILES)
    @pytest.mark.parametrize("key", EXCEPTION_KEYS)
    def test_key_present_with_message(self, filename, key):
        exceptions = _load(filename)["exceptions"]
        assert key in exceptions, f"{filename} is missing exceptions.{key}"
        assert exceptions[key]["message"].strip()

    @pytest.mark.parametrize("key", EXCEPTION_KEYS)
    def test_placeholders_match_across_files(self, key):
        expected = _placeholders(_load("strings.json")["exceptions"][key]["message"])
        for filename in LANGUAGE_FILES:
            actual = _placeholders(_load(filename)["exceptions"][key]["message"])
            assert actual == expected, f"{filename} exceptions.{key}: {actual} != {expected}"

    def test_invalid_slot_has_min_max(self):
        message = _load("strings.json")["exceptions"]["invalid_slot"]["message"]
        assert _placeholders(message) == {"min", "max"}

    def test_lock_not_found_ieee_has_ieee(self):
        message = _load("strings.json")["exceptions"]["lock_not_found_ieee"]["message"]
        assert _placeholders(message) == {"ieee"}

    def test_multiple_locks_lists_the_ieees(self):
        message = _load("strings.json")["exceptions"]["multiple_locks"]["message"]
        assert _placeholders(message) == {"ieees"}

    def test_invalid_pin_names_the_lock_s_range(self):
        """The range comes from the lock, so the text cannot hardcode 4-8."""
        message = _load("strings.json")["exceptions"]["invalid_pin"]["message"]
        assert _placeholders(message) == {"min", "max"}


class TestOptionsErrors:
    """Form errors in the options flow, filled from description_placeholders."""

    def test_same_error_keys_everywhere(self):
        base = set(_load("strings.json")["options"]["error"])
        for filename in LANGUAGE_FILES:
            keys = set(_load(filename)["options"]["error"])
            assert keys == base, f"{filename}: missing {base - keys}, extra {keys - base}"

    @pytest.mark.parametrize("filename", LANGUAGE_FILES)
    def test_placeholders_match_across_files(self, filename):
        base = _load("strings.json")["options"]["error"]
        errors = _load(filename)["options"]["error"]
        for key, value in base.items():
            assert _placeholders(errors[key]) == _placeholders(value), (
                f"{filename} options.error.{key}: placeholders differ"
            )

    def test_invalid_pin_names_the_lock_s_range(self):
        message = _load("strings.json")["options"]["error"]["invalid_pin"]
        assert _placeholders(message) == {"min", "max"}


class TestRuntimeSection:
    """Runtime strings are read by localize.py, not by HA."""

    def test_all_languages_have_same_runtime_keys(self):
        base = set(_load("strings.json")[RUNTIME_SECTION])
        for filename in LANGUAGE_FILES:
            keys = set(_load(filename)[RUNTIME_SECTION])
            assert keys == base, f"{filename}: missing {base - keys}, extra {keys - base}"

    def test_placeholders_match_across_languages(self):
        base = _load("strings.json")[RUNTIME_SECTION]
        for filename in LANGUAGE_FILES:
            runtime = _load(filename)[RUNTIME_SECTION]
            for key, value in base.items():
                assert _placeholders(runtime[key]) == _placeholders(value), (
                    f"{filename} {RUNTIME_SECTION}.{key}: placeholders differ"
                )

    @pytest.mark.parametrize("filename", FILES)
    def test_no_em_dash(self, filename):
        """User-facing strings use a colon or parentheses, not an em-dash.

        Covers every section (config, options, entity, services, common),
        not only the runtime strings, since all of it reaches the user.
        """

        def walk(node, path):
            if isinstance(node, dict):
                for key, value in node.items():
                    yield from walk(value, f"{path}.{key}" if path else key)
            elif isinstance(node, str):
                yield path, node

        for path, value in walk(_load(filename), ""):
            assert EM_DASH not in value, f"{filename} {path} contains an em-dash"

    @pytest.mark.parametrize("filename", FILES)
    def test_no_empty_values(self, filename):
        for key, value in _load(filename)[RUNTIME_SECTION].items():
            assert value.strip(), f"{filename} {RUNTIME_SECTION}.{key} is empty"


def _keys_used_in_code():
    """Collect runtime keys the Python code looks up.

    Two sources: literal `.get("key")` calls on a `strings`/`s` object, and
    the `{action}_{source}` keys format_activity builds at runtime.
    """
    keys = set()
    for module in (
        "sensor.py",
        "config_flow.py",
        "coordinator.py",
        "services.py",
        "localize.py",
        "notifier.py",
        "notify_rules.py",
    ):
        with open(_component_path(module)) as f:
            tree = ast.parse(f.read())
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
                continue
            if node.func.attr != "get" or not node.args:
                continue
            receiver = node.func.value
            is_strings = (
                isinstance(receiver, ast.Name) and receiver.id in ("strings", "s")
            ) or (isinstance(receiver, ast.Attribute) and receiver.attr == "strings")
            if not is_strings:
                continue
            first = node.args[0]
            if isinstance(first, ast.Constant) and isinstance(first.value, str):
                keys.add(first.value)

    c = _load_const()
    sources = [
        c["SOURCE_ZIGBEE"],
        c["SOURCE_KEYPAD"],
        c["SOURCE_FINGERPRINT"],
        c["SOURCE_RFID"],
        c["SOURCE_AUTO"],
        c["SOURCE_UNATTRIBUTED"],
        c["SOURCE_UNKNOWN"],
    ]
    for action in (c["ACTION_LOCK"], c["ACTION_UNLOCK"]):
        for source in sources:
            keys.add(f"{action}_{source}")
    keys.add("activity_unknown")
    return keys


class TestIconsFile:
    """icons.json is the only place an icon is named.

    Home Assistant's own reading of the file is tested in
    tests_ha/test_icons.py; this is the shape check that runs without
    Home Assistant installed.
    """

    def test_entity_keys_match_the_entity_section(self):
        """Every named sensor has an icon, and no icon names a stranger."""
        icons = _load("icons.json")["entity"]["sensor"]
        names = _load("strings.json")["entity"]["sensor"]
        assert set(icons) == set(names)

    def test_every_service_has_an_icon(self):
        """Top-level keys in services.yaml, read without a YAML parser.

        tests/ runs where only ruff and pytest are installed, so the
        actions are picked out by indentation instead.
        """
        with open(_component_path("services.yaml"), encoding="utf-8") as f:
            services = re.findall(r"^(\w+):$", f.read(), re.MULTILINE)
        assert services, "no actions found in services.yaml"
        icons = _load("icons.json")["services"]
        assert set(icons) == set(services)

    def test_every_icon_is_an_mdi_name(self):
        icons = _load("icons.json")
        for key, value in icons["entity"]["sensor"].items():
            assert value["default"].startswith("mdi:"), f"entity.sensor.{key}"
        for key, value in icons["services"].items():
            assert value.startswith("mdi:"), f"services.{key}"


class TestRuntimeKeysUsedInCode:
    """Every key the code asks for must exist in every language file."""

    def test_collector_finds_something(self):
        """Guard against the ast collector silently matching nothing."""
        keys = _keys_used_in_code()
        assert "slots_known" in keys
        assert "set_pin_capacity_unknown" in keys
        assert "slots_none_known" in keys
        assert "slot_label" in keys
        assert "slot_fallback_name" in keys
        assert "notification_with_lock" in keys
        assert "notify_no_channels" in keys

    @pytest.mark.parametrize("filename", FILES)
    def test_all_used_keys_exist(self, filename):
        runtime = _load(filename)[RUNTIME_SECTION]
        missing = sorted(k for k in _keys_used_in_code() if k not in runtime)
        assert not missing, f"{filename} {RUNTIME_SECTION} is missing: {missing}"


@pytest.mark.parametrize("filename", FILES)
def test_an_unreachable_lock_is_woken_with_the_knob_or_a_code(filename):
    """The wording is the fix here, so the wording is what is checked."""
    data = _load(filename)
    for text in (
        data["options"]["error"]["lock_unreachable"],
        data["exceptions"]["lock_unreachable"]["message"],
    ):
        missing = [phrase for phrase in WAKES_THE_LOCK[filename] if phrase not in text]
        assert not missing, f"{filename}: lock_unreachable does not say {missing}: {text}"
