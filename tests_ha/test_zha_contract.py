"""The installed ZHA still matches what conftest.py and zha.py assume of it.

tests_ha cannot import homeassistant.components.zha.helpers, since it needs
the zha library, so conftest.py puts a stand-in for get_zha_gateway_proxy in
sys.modules. Every other test here then runs against that stand-in, and a
rename or a new contract in Home Assistant would pass them all and break
only in production.

This test reads helpers.py from the installed Home Assistant, compiles the
real get_zha_gateway_proxy and get_zha_data together with the HAZHAData
dataclass they build, and runs them next to the stand-in on the same fake
hass. Nothing else from helpers.py is executed, so the zha library is not
needed. The two dispatcher signals watch_device_rebuilds listens for are held
to the same file. It runs on both pinned targets.
"""

from __future__ import annotations
import __future__

import ast
import collections
import dataclasses
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import homeassistant.components
import pytest

from custom_components.onesti_lock import zha as zha_module

HELPERS_PATH = Path(homeassistant.components.__path__[0]) / "zha" / "helpers.py"
# What zha.py imports, and what the stand-in in conftest.py mimics.
CONTRACT = "get_zha_gateway_proxy"
# What the real function leans on, compiled alongside it.
SUPPORT = ("get_zha_data", "HAZHAData")


def _real_helpers() -> dict[str, Any]:
    """The contract function and its support, compiled from the installed source."""
    tree = ast.parse(HELPERS_PATH.read_text(), filename=str(HELPERS_PATH))
    wanted = {CONTRACT, *SUPPORT}
    nodes = [
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef | ast.ClassDef) and node.name in wanted
    ]
    found = {node.name for node in nodes}
    assert found == wanted, f"missing from {HELPERS_PATH}: {sorted(wanted - found)}"

    from homeassistant.components.zha.const import DATA_ZHA

    namespace: dict[str, Any] = {
        "DATA_ZHA": DATA_ZHA,
        "collections": collections,
        "dataclasses": dataclasses,
    }
    module = ast.Module(body=nodes, type_ignores=[])
    # Annotations name ZHA and zigpy types that are not importable here.
    code = compile(module, str(HELPERS_PATH), "exec", flags=__future__.annotations.compiler_flag, dont_inherit=True)
    exec(code, namespace)
    return namespace


@pytest.fixture(scope="module")
def real() -> dict[str, Any]:
    return _real_helpers()


@pytest.fixture
def stand_in():
    """The function tests_ha actually runs against."""
    return sys.modules["homeassistant.components.zha.helpers"].get_zha_gateway_proxy


def test_zha_keeps_its_data_under_the_key_the_fixtures_use() -> None:
    """mock_zha in conftest.py writes hass.data["zha"]."""
    from homeassistant.components.zha.const import DATA_ZHA

    assert DATA_ZHA == "zha"


def test_a_running_gateway_is_returned(real, stand_in) -> None:
    gateway_proxy = object()
    hass_real = SimpleNamespace(data={"zha": real["HAZHAData"](gateway_proxy=gateway_proxy)})
    hass_stand_in = SimpleNamespace(data={"zha": SimpleNamespace(gateway_proxy=gateway_proxy)})

    assert real[CONTRACT](hass_real) is gateway_proxy
    assert stand_in(hass_stand_in) is gateway_proxy


def test_no_gateway_raises_value_error(real, stand_in) -> None:
    """zha.py catches exactly ValueError and reads it as ZHA not running."""
    with pytest.raises(ValueError):
        real[CONTRACT](SimpleNamespace(data={"zha": real["HAZHAData"]()}))
    with pytest.raises(ValueError):
        stand_in(SimpleNamespace(data={"zha": SimpleNamespace(gateway_proxy=None)}))


def test_zha_never_set_up_raises_value_error(real, stand_in) -> None:
    """With nothing under hass.data["zha"] both still raise, not KeyError."""
    with pytest.raises(ValueError):
        real[CONTRACT](SimpleNamespace(data={}))
    with pytest.raises(ValueError):
        stand_in(SimpleNamespace(data={}))


def _method(name: str, namespace: dict[str, Any]) -> Any:
    """One method compiled from the installed helpers.py, or None without it."""
    tree = ast.parse(HELPERS_PATH.read_text(), filename=str(HELPERS_PATH))
    nodes = [node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and node.name == name]
    if not nodes:
        return None
    assert len(nodes) == 1, name
    nodes[0].decorator_list = []
    code = compile(
        ast.Module(body=nodes, type_ignores=[]),
        str(HELPERS_PATH),
        "exec",
        flags=__future__.annotations.compiler_flag,
        dont_inherit=True,
    )
    exec(code, namespace)
    return namespace[name]


def test_zha_says_the_device_is_initialized_after_moving_the_proxy() -> None:
    """watch_device_rebuilds looks the cluster up when the message arrives.

    The zha library is not installed, so its constants are given here as
    they read in zha 0.0.59, 2.3.1 and 2.5.2.
    """
    old, new = object(), SimpleNamespace(ieee="ieee")
    sent: list[tuple[Any, str, dict]] = []
    proxy = SimpleNamespace(device=old, zha_device_info={})
    proxy.async_rebind_device = lambda device: setattr(proxy, "device", device)
    gateway_proxy = SimpleNamespace(
        hass=None,
        gateway=SimpleNamespace(get_device=lambda ieee: new),
        device_proxies={"ieee": proxy},
        _async_get_or_create_device_proxy=lambda device: proxy,
        _create_entity_metadata=lambda proxy: None,
    )
    handler = _method(
        "handle_device_fully_initialized",
        {
            "ATTR_TYPE": "type",
            "ZHA_GW_MSG": "zha_gateway_message",
            "ZHA_GW_MSG_DEVICE_FULL_INIT": "device_fully_initialized",
            "ZHA_GW_MSG_DEVICE_INFO": "device_info",
            "DEVICE_PAIRING_STATUS": "pairing_status",
            "SIGNAL_ADD_ENTITIES": "zha_add_entities",
            "async_dispatcher_send": lambda hass, signal, *args: sent.append((proxy.device, signal, *args)),
        },
    )

    handler(
        gateway_proxy,
        SimpleNamespace(
            new_join=False,
            device_info=SimpleNamespace(ieee="ieee", pairing_status=SimpleNamespace(name="CONFIGURED")),
        ),
    )

    messages = [m for m in sent if m[1] == zha_module._SIGNAL_GATEWAY_MESSAGE]
    assert [m[2]["type"] for m in messages] == [zha_module._MESSAGE_FULLY_INITIALIZED]
    if "def async_rebind_device" in HELPERS_PATH.read_text():
        assert messages[0][0] is new


def test_zha_says_when_a_reconfigure_ends() -> None:
    if "def async_rebind_device" not in HELPERS_PATH.read_text():
        pytest.skip("this ZHA keeps the device object through a reconfigure")
    from homeassistant.components.zha.const import SIGNAL_DEVICE_RECONFIGURE_EVENT

    sent: list[str] = []
    handler = _method(
        "handle_zha_device_configured",
        {
            "SIGNAL_DEVICE_RECONFIGURE_EVENT": SIGNAL_DEVICE_RECONFIGURE_EVENT,
            "async_dispatcher_send": lambda hass, signal, message: sent.append(signal),
        },
    )
    handler(SimpleNamespace(gateway_proxy=SimpleNamespace(hass=None)), None)

    assert sent == [zha_module._SIGNAL_DEVICE_RECONFIGURE]


# The zha library releases whose Device.issue_cluster_command was read when
# ZhaLockTransport.send started calling the zigpy cluster directly, mapped
# to the zigpy each one pins. send mirrors what that method does: the
# command called on the cluster by id with zigpy's default timeout and no
# manufacturer code, a None answer is success, an exception handed back is
# a failure, and a status field other than SUCCESS is a failure. When a
# target moves to a zha release not listed here, read its
# issue_cluster_command and zigpy's DoorLock set_pin_code/clear_pin_code
# field names again, then add it. 2.3.1 (HA 2026.10) and 2.5.2 (HA 2026.12)
# have the same issue_cluster_command as 2.2.2, and zigpy 2.3.0 and 2.5.2 the
# same field names. zigpy 2.5.2 types the status of the Set PIN Code Response
# as SetPinOrIdStatus instead of foundation.Status; both are integer enums, and
# test_rejection.py runs send against the real response.
READ_ZHA_RELEASES = {"0.0.59": "0.80.1", "2.2.2": "2.2.0", "2.3.1": "2.3.0", "2.5.2": "2.5.2"}


def test_zha_release_is_one_whose_command_path_was_read() -> None:
    manifest = Path(homeassistant.components.__path__[0]) / "zha" / "manifest.json"
    requirements = json.loads(manifest.read_text())["requirements"]
    zha_pins = [r.split("==", 1)[1] for r in requirements if r.startswith("zha==")]

    assert len(zha_pins) == 1, requirements
    assert zha_pins[0] in READ_ZHA_RELEASES, (
        f"HA now ships zha {zha_pins[0]}; re-read its issue_cluster_command against ZhaLockTransport.send"
    )
