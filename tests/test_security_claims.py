"""Keeps the claims in SECURITY.md true.

SECURITY.md says what the integration does and does not do. When a test here
turns red, either the code or the text is wrong, and they are fixed together.
The guards catch ordinary code, not something hidden on purpose.

Python is read as a syntax tree, so words in comments and docstrings do not
count, and only the files the release ZIP packs are read. Every guard is also
run on code it must stop; otherwise it could be green because it sees nothing.

That a PIN stays out of logs, events, states, storage and diagnostics is held
by value in tests_ha/test_pin_canary.py and by name in
tests/test_no_pin_exposure.py, and the empty requirements in the manifest by
tests/test_component_boundaries.py. None of that is repeated here.
"""

from __future__ import annotations

import ast
import re
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
COMPONENT = REPO / "custom_components" / "onesti_lock"
SECURITY = (REPO / "SECURITY.md").read_text(encoding="utf-8")

sys.path.insert(0, str(REPO / "scripts"))

import release_publish  # noqa: E402

from .conftest import load_component_module  # noqa: E402

# The standard library is fine, except what opens a network connection, starts
# a process, runs code or unpacks objects that can run code.
FORBIDDEN_MODULES = frozenset(
    {
        "_socket",
        "_ssl",
        "builtins",
        "code",
        "codeop",
        "ctypes",
        "dbm",
        "ftplib",
        "http",
        "imaplib",
        "importlib",
        "marshal",
        "multiprocessing",
        "os",
        "pickle",
        "poplib",
        "posix",
        "pty",
        "runpy",
        "shelve",
        "shutil",
        "smtplib",
        "socket",
        "socketserver",
        "ssl",
        "subprocess",
        "tempfile",
        "urllib",
        "webbrowser",
        "xmlrpc",
    }
)
# probatio is the name mypy sees for voluptuous, under TYPE_CHECKING only.
THIRD_PARTY = frozenset({"homeassistant", "voluptuous", "probatio", "zigpy"})
FORBIDDEN_BUILTINS = frozenset({"eval", "exec", "compile", "__import__", "open"})
FORBIDDEN_NAMES = frozenset(
    {
        # Home Assistant's HTTP clients, and ways in from outside.
        "aiohttp_client",
        "httpx_client",
        "async_get_clientsession",
        "async_create_clientsession",
        "get_async_client",
        "HomeAssistantView",
        "register_view",
        "webhook",
        "websocket_api",
        # asyncio reaches the network and other programs without an import.
        "open_connection",
        "create_connection",
        "create_datagram_endpoint",
        "create_subprocess_exec",
        "create_subprocess_shell",
        "subprocess_exec",
        "subprocess_shell",
        # Files written outside Home Assistant's own storage.
        "write_text",
        "write_bytes",
        "unlink",
        "rmdir",
        "rmtree",
    }
)
# Ways to a lock besides cluster.command(): zigpy's other calls that transmit,
# and zigpy's and ZHA's named lock commands.
OTHER_WAYS_TO_THE_LOCK = frozenset(
    {
        "request",
        "reply",
        "general_command",
        "client_command",
        "write_attributes",
        "write_attributes_raw",
        "lock_door",
        "unlock_door",
        "unlock_with_timeout",
        "toggle_door",
        "set_pin_code",
        "clear_pin_code",
        "clear_all_pin_codes",
        "get_pin_code",
        "async_lock",
        "async_unlock",
        "async_open",
        "issue_cluster_command",
    }
)
OPEN_REGISTRATIONS = frozenset(
    {
        "register",
        "async_register",
        "async_register_entity_service",
        "async_register_platform_entity_service",
        "async_register_batched_entity_service",
        "async_register_batched_platform_entity_service",
    }
)
FILE_TYPES = frozenset({".py", ".json", ".yaml", ".png"})

# What SECURITY.md says the integration sends. A new row here is a new thing
# the integration can do to someone's door, and belongs in that text too.
LOCK_COMMANDS = [("clear_pin", "0x7"), ("clear_slot", "0x7"), ("set_pin", "0x5")]
SERVICE_CALLS = {
    "notifier.py": [("_async_send", "notify.*"), ("_async_send", "notify.send_message")],
    "repairs.py": [("async_step_turn_off", "recorder.purge_entities")],
    "zha.py": [("wake", "lock.lock")],
}
EVENTS = ["onesti_lock_activity"]
ADMIN_ACTIONS = ["clear_pin", "clear_slot", "set_name", "set_pin"]
# NumberOfPINUsersSupported, MaxPINCodeLength, MinPINCodeLength.
ATTRIBUTES_READ = [0x0012, 0x0017, 0x0018]


def packed_files() -> list[str]:
    """Component-relative paths of what the ZIP installs, from the build's own rule.

    Git lists them, since the ZIP is packed from git: caches and .DS_Store in
    the directory never reach it. New files count before they are committed.
    """
    listed = subprocess.run(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        cwd=COMPONENT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return [
        name
        for name in sorted(filter(None, listed.split("\0")))
        if (COMPONENT / name).is_file() and not release_publish.is_excluded(name)
    ]


def packed_sources() -> dict[str, str]:
    return {
        name: (COMPONENT / name).read_text(encoding="utf-8") for name in packed_files() if name.endswith(".py")
    }


def forbidden_imports(source: str) -> list[str]:
    found = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            modules = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            modules = [node.module or ""]
        else:
            continue
        for module in modules:
            root = module.split(".")[0]
            if root in FORBIDDEN_MODULES or (root not in sys.stdlib_module_names and root not in THIRD_PARTY):
                found.append(f"{node.lineno}: {module}")
    return found


def forbidden_names(source: str) -> list[str]:
    found = []
    for node in ast.walk(ast.parse(source)):
        names: list[str] = []
        if isinstance(node, ast.Name):
            # A bare `compile` is the builtin; `re.compile` is an attribute.
            names = [node.id] if node.id in FORBIDDEN_NAMES | FORBIDDEN_BUILTINS else []
        elif isinstance(node, ast.Attribute):
            names = [node.attr] if node.attr in FORBIDDEN_NAMES | OTHER_WAYS_TO_THE_LOCK else []
        elif isinstance(node, ast.Import | ast.ImportFrom):
            parts = [part for alias in node.names for part in alias.name.split(".")]
            parts += (getattr(node, "module", None) or "").split(".")
            names = [part for part in parts if part in FORBIDDEN_NAMES]
        found += [f"{node.lineno}: {name}" for name in names]
    return found


def _calls(source: str, method: str) -> list[tuple[str, ast.Call]]:
    """(enclosing function, call) for every `something.method(...)`."""
    found = []

    def visit(node: ast.AST, function: str) -> None:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            function = node.name
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == method:
            found.append((function, node))
        for child in ast.iter_child_nodes(node):
            visit(child, function)

    visit(ast.parse(source), "<module>")
    return found


def _mentions(source: str, method: str) -> int:
    """Every use of the attribute, called or handed on as a value."""
    return sum(isinstance(node, ast.Attribute) and node.attr == method for node in ast.walk(ast.parse(source)))


def _literal(node: ast.expr | None) -> object:
    return node.value if isinstance(node, ast.Constant) else None


def lock_commands(source: str) -> list[tuple[str, str]]:
    """(function, command) for each coordinator send. "?" is one that is not a literal."""
    found = []
    for function, call in _calls(source, "_send"):
        command = _literal(call.args[0] if call.args else None)
        found.append((function, hex(command) if isinstance(command, int) else "?"))
    found += [("?", "?")] * (_mentions(source, "_send") - len(found))
    return sorted(found)


def service_calls(source: str) -> list[tuple[str, str]]:
    """(function, domain.service) for each Home Assistant action the code calls.

    "lock.*" is a service that is not a literal, "?" a domain that is not.
    """
    found = []
    for function, call in _calls(source, "async_call"):
        parts = [_literal(arg) for arg in call.args[:2]]
        if len(parts) == 2 and isinstance(parts[0], str):
            found.append((function, f"{parts[0]}.{parts[1] if isinstance(parts[1], str) else '*'}"))
        else:
            found.append((function, "?"))
    found += [("?", "?")] * (_mentions(source, "async_call") - len(found))
    return sorted(found)


def events(source: str) -> list[object]:
    found = [_literal(call.args[0] if call.args else None) for _, call in _calls(source, "async_fire")]
    return found + [None] * (_mentions(source, "async_fire") - len(found) + _mentions(source, "async_fire_internal"))


def open_actions(source: str) -> list[str]:
    """Every use of a Home Assistant helper that registers an action for all users."""
    found = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Attribute):
            names = [node.attr]
        elif isinstance(node, ast.ImportFrom):
            names = [alias.name for alias in node.names]
        else:
            continue
        found += [f"{node.lineno}: {name}" for name in names if name in OPEN_REGISTRATIONS]
    return found


def admin_actions(source: str) -> list[object]:
    """The name of each action registered for administrators. None is one that is not a literal."""
    return [
        _literal(node.args[2] if len(node.args) > 2 else None)
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Call) and ast.unparse(node.func).split(".")[-1] == "async_register_admin_service"
    ]


def searches(text: str) -> list[str]:
    """The grep commands in SECURITY.md's code blocks, in order."""
    blocks = re.findall(r"^```bash\n(.*?)^```", text, re.MULTILINE | re.DOTALL)
    return [line for block in blocks for line in block.splitlines() if line.startswith("grep ")]


NOTHING_SEARCH, SENDS_SEARCH = searches(SECURITY)
NUMBERS = {word: n for n, word in enumerate(["one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"], start=1)}


def promised_hits(text: str) -> int:
    """How many places SECURITY.md says the second search finds."""
    (word,) = re.findall(r"It should find (\w+): ", text)
    return NUMBERS[word]


def _section(heading: str) -> str:
    """What SECURITY.md says under one ### heading."""
    (_, rest) = SECURITY.split(f"\n### {heading}\n", 1)
    return re.split(r"^#{2,3} ", rest, maxsplit=1, flags=re.MULTILINE)[0]


def _run(command: str, root: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(shlex.split(command), cwd=root, capture_output=True, text=True, check=False)


def _across(guard) -> dict[str, list]:
    return {name: found for name, source in packed_sources().items() if (found := guard(source))}


# -- The integration as it is --


@pytest.mark.parametrize("guard", [forbidden_imports, forbidden_names])
def test_the_code_stays_inside_home_assistant(guard) -> None:
    assert _across(guard) == {}


def test_the_only_file_opened_is_a_translation() -> None:
    """localize.py reads the shipped translations. A mode would make it a write."""
    opened = {name: calls for name, source in packed_sources().items() if (calls := _calls(source, "open"))}
    assert list(opened) == ["localize.py"]
    ((function, call),) = opened["localize.py"]
    assert (function, call.args, [k.arg for k in call.keywords]) == ("_read_section", [], ["encoding"])


def test_the_lock_gets_two_commands_and_no_others() -> None:
    assert _across(lock_commands) == {"coordinator.py": LOCK_COMMANDS}


def test_the_commands_have_one_way_to_the_lock() -> None:
    """_send passes its command to the transport, and nothing else reaches the transport."""
    senders = {name: [f for f, _ in calls] for name, s in packed_sources().items() if (calls := _calls(s, "send"))}
    assert senders == {"coordinator.py": ["_send"]}
    cluster = {name: [f for f, _ in calls] for name, s in packed_sources().items() if (calls := _calls(s, "command"))}
    assert cluster == {"zha.py": ["send"]}
    for method in ("send", "command"):
        assert sum(_mentions(source, method) for source in packed_sources().values()) == 1


def test_the_only_actions_called_lock_the_door_notify_and_delete_history() -> None:
    assert _across(service_calls) == SERVICE_CALLS


def test_the_text_names_the_actions_called() -> None:
    section = _section("What it can do to the lock")
    for action in ("`lock.lock`", "`notify`", "`recorder.purge_entities`"):
        assert action in section


def test_a_notification_is_a_title_and_a_message() -> None:
    """Both notify calls send what build_message made, and it makes no more than that."""
    sent = [ast.unparse(call.args[2]) for _, call in _calls(packed_sources()["notifier.py"], "async_call")]
    assert sent == ["{'entity_id': channel.channel_id, **data}", "data"]
    sources = [
        ast.unparse(node.value)
        for node in ast.walk(ast.parse(packed_sources()["notifier.py"]))
        if isinstance(node, ast.Assign) and [ast.unparse(target) for target in node.targets] == ["data"]
    ]
    assert len(sources) == 1
    assert sources[0].startswith("build_message(")
    build_message = load_component_module("notify_rules").build_message
    keys = [set(build_message({}, "Front door", "Unlocked", takes_title=titled)) for titled in (True, False)]
    assert keys == [{"title", "message"}, {"message"}]


def test_notifications_are_off_until_a_channel_is_chosen() -> None:
    assert "Off until you choose a channel" in _section("Notifications")
    assert load_component_module("notify_rules").parse_settings({}).channels == []


def test_the_text_says_what_a_notification_holds_and_who_can_read_it() -> None:
    """The form of the message is held above; this holds that the reader is told."""
    section = _section("Notifications")
    for claim in ("the name of the lock", "the activity sensor's sentence", "A PIN code is never in it", "Google"):
        assert claim in section
    summary = SECURITY.split("## In short", 1)[1].split("\n## ", 1)[0]
    assert "(#notifications)" in summary


def test_the_only_event_fired_is_the_activity_event() -> None:
    assert _across(events) == {"events.py": EVENTS}


def test_the_actions_are_for_administrators() -> None:
    """That Home Assistant then refuses other users is tested in tests_ha/test_services_access.py."""
    assert "Only administrators can use the four `onesti_lock` actions" in SECURITY
    assert _across(open_actions) == {}
    assert {name: sorted(found) for name, found in _across(admin_actions).items()} == {"services.py": ADMIN_ACTIONS}


def test_the_attributes_read_say_nothing_about_a_pin() -> None:
    """0x0101, the last used PIN, must never join the list."""
    calls = {name: calls for name, source in packed_sources().items() if (calls := _calls(source, "read_attributes"))}
    assert list(calls) == ["zha.py"]
    ((_, call),) = calls["zha.py"]
    assert [ast.unparse(arg) for arg in call.args] == ["_CAPABILITY_ATTR_IDS"]
    (value,) = [
        node.value
        for node in ast.parse(packed_sources()["zha.py"]).body
        if isinstance(node, ast.AnnAssign) and ast.unparse(node.target) == "_CAPABILITY_ATTR_IDS"
    ]
    assert ast.literal_eval(value) == ATTRIBUTES_READ


def test_the_zip_holds_only_known_file_types() -> None:
    assert [name for name in packed_files() if Path(name).suffix not in FILE_TYPES] == []


# -- The commands SECURITY.md gives the reader --


def test_the_first_search_finds_nothing() -> None:
    result = _run(NOTHING_SEARCH, REPO)
    # grep gives 1 for no match and 2 for an error, such as a path that is gone.
    assert (result.returncode, result.stdout, result.stderr) == (1, "", "")


def test_the_second_search_shows_what_the_text_says() -> None:
    result = _run(SENDS_SEARCH, REPO)
    assert result.returncode == 0, result.stderr
    groups = [group.strip() for group in result.stdout.split("--\n")]
    assert len(groups) == promised_hits(SECURITY)
    by_file = {
        name: [group for group in groups if group.startswith(f"custom_components/onesti_lock/{name}:")]
        for name in ("coordinator.py", "notifier.py", "repairs.py", "zha.py")
    }
    assert [re.findall(r"0x\w{4}", group) for group in by_file["coordinator.py"]] == [["0x0005"], ["0x0007"], ["0x0007"]]
    assert sum(map(len, by_file.values())) == len(groups), "a hit in a file the text does not name"
    entity, action = by_file["notifier.py"]
    assert '"notify", "send_message"' in entity
    assert '"notify", channel.channel_id' in action
    (purge,) = by_file["repairs.py"]
    assert '"recorder", "purge_entities"' in purge
    wake, send, read = by_file["zha.py"]
    assert '"lock", "lock"' in wake
    assert "cluster.command(command" in send
    assert "read_attributes(_CAPABILITY_ATTR_IDS)" in read


def test_vulnerabilities_are_reported_in_private() -> None:
    assert "https://github.com/fredrik-lindseth/onesti-lock/security/advisories/new" in SECURITY


# -- The guards see what they are there to stop --


@pytest.mark.parametrize(
    ("guard", "source"),
    [
        (forbidden_imports, "import requests"),
        (forbidden_imports, "def f():\n    from urllib.request import urlopen"),
        (forbidden_imports, "import subprocess as s"),
        (forbidden_imports, "from importlib import import_module"),
        (forbidden_imports, "import pickle"),
        (forbidden_names, "from homeassistant.helpers.aiohttp_client import async_get_clientsession"),
        (forbidden_names, "asyncio.open_connection('x', 1)"),
        (forbidden_names, "from homeassistant.components import webhook"),
        (forbidden_names, "eval('1')"),
        (forbidden_names, "exec('1')"),
        (forbidden_names, "open('x')"),
        (forbidden_names, "Path('x').write_text('y')"),
        (forbidden_names, "cluster.unlock_door()"),
        (forbidden_names, "entity.async_unlock()"),
        (forbidden_names, "cluster.request(False, 1, None)"),
        (forbidden_names, "cluster.write_attributes({})"),
        (open_actions, "hass.services.async_register(DOMAIN, 'set_pin', f)"),
        (open_actions, "register = hass.services.async_register"),
        (open_actions, "hass.services.register(DOMAIN, 'set_pin', f)"),
        (open_actions, "component.async_register_batched_entity_service('set_pin', None, f)"),
        (open_actions, "platform.async_register_entity_service('set_pin', None, 'f')"),
        (open_actions, "from homeassistant.helpers.service import async_register_platform_entity_service as r"),
    ],
)
def test_the_guards_stop_a_breach(guard, source: str) -> None:
    assert guard(source)


def test_compiling_a_pattern_is_not_a_breach() -> None:
    assert not forbidden_names("re.compile('x')")


@pytest.mark.parametrize(
    ("guard", "source", "expected"),
    [
        (lock_commands, "def f(self):\n    self._send(0x0001, {})", [("f", "0x1")]),
        (lock_commands, "def f(self, c):\n    self._send(c, {})", [("f", "?")]),
        (lock_commands, "def f(self):\n    g = self._send", [("?", "?")]),
        (service_calls, "def f(h):\n    h.services.async_call('lock', 'unlock')", [("f", "lock.unlock")]),
        (service_calls, "def f(h, s):\n    h.services.async_call('lock', s)", [("f", "lock.*")]),
        (service_calls, "def f(h, d):\n    h.services.async_call(d, 'lock')", [("f", "?")]),
        (service_calls, "def f(h):\n    g = h.services.async_call", [("?", "?")]),
        (events, "hass.bus.async_fire('other', {})", ["other"]),
        (events, "hass.bus.async_fire(name)", [None]),
        (events, "hass.bus.async_fire_internal('x')", [None]),
        (admin_actions, "async_register_admin_service(hass, DOMAIN, 'unlock', f)", ["unlock"]),
        (admin_actions, "service.async_register_admin_service(hass, DOMAIN, name, f)", [None]),
    ],
)
def test_the_lists_show_a_new_entry(guard, source: str, expected: list) -> None:
    assert guard(source) == expected


@pytest.mark.parametrize(
    ("search", "line"),
    [
        (NOTHING_SEARCH, "import requests\n"),
        (NOTHING_SEARCH, "x = eval(y)\n"),
        (SENDS_SEARCH, "await self._send(0x0001, {})\n"),
        (SENDS_SEARCH, 'hass.services.async_call("lock", "unlock")\n'),
        (SENDS_SEARCH, "await cluster.read_attributes([0x0101])\n"),
    ],
)
def test_the_searches_find_a_breach(tmp_path: Path, search: str, line: str) -> None:
    package = tmp_path / "custom_components" / "onesti_lock"
    package.mkdir(parents=True)
    (package / "x.py").write_text(line, encoding="utf-8")
    assert _run(search, tmp_path).returncode == 0
