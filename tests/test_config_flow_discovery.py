"""Behavioral tests for config flow device discovery.

Issue #5: a Connect Module can report a sibling model name (a CodePRO
presenting as NimlyTwist), so the model string must not gate discovery.
These tests run the real async_step_user against fake ZHA proxies and
verify that any Onesti device with a Door Lock cluster is offered,
regardless of model string, and that non-lock or foreign devices are not.

CI installs only pytest, so homeassistant and voluptuous are stubbed and
the coroutines run under asyncio.run().
"""
from __future__ import annotations

import asyncio
import types

from .conftest import load_component_module

config_flow = load_component_module("config_flow")
zha = load_component_module("zha")

DOORLOCK_CLUSTER_ID = 0x0101


class FakeEndpoint:
    def __init__(self, cluster_ids):
        self.in_clusters = {cid: object() for cid in cluster_ids}


class FakeZigpyDevice:
    """The deepest object in the chain, the one holding endpoints."""

    def __init__(self, manufacturer, model, cluster_ids=(DOORLOCK_CLUSTER_ID,)):
        self.manufacturer = manufacturer
        self.model = model
        self.endpoints = {0: FakeEndpoint([]), 11: FakeEndpoint(cluster_ids)}


class FakeProxy:
    """ZHADeviceProxy: metadata on .device, clusters one level deeper."""

    def __init__(self, zigpy_device):
        self.device = types.SimpleNamespace(
            manufacturer=zigpy_device.manufacturer,
            model=zigpy_device.model,
            device=zigpy_device,
        )


def _make_flow(proxies, existing_ieees=(), ignored_ieees=()):
    flow = config_flow.OnestiLockConfigFlow()
    gateway = types.SimpleNamespace(
        gateway_proxy=types.SimpleNamespace(device_proxies=proxies)
    )
    flow.hass = types.SimpleNamespace(data={"zha": gateway})
    entries = [
        types.SimpleNamespace(
            entry_id=f"entry-{ieee}", source="user", unique_id=ieee, data={"ieee": ieee}
        )
        for ieee in existing_ieees
    ]
    # An ignored entry carries no data at all, only the unique id.
    entries += [
        types.SimpleNamespace(
            entry_id=f"ignored-{ieee}",
            source=config_flow.SOURCE_IGNORE,
            unique_id=ieee,
            data={},
        )
        for ieee in ignored_ieees
    ]
    flow._async_current_entries = lambda include_ignore=None: entries
    return flow


def _offered_devices(result):
    assert result["type"] == "form", result
    markers = list(result["data_schema"].schema)
    return result["data_schema"].schema[markers[0]].container


class TestHasDoorLockCluster:
    def test_found_two_levels_down(self):
        proxy = FakeProxy(FakeZigpyDevice("Onesti Products AS", "NimlyPRO"))
        assert zha.has_door_lock_cluster(proxy)

    def test_absent(self):
        proxy = FakeProxy(
            FakeZigpyDevice("Onesti Products AS", "NimlyPRO", cluster_ids=(0x0006,))
        )
        assert not zha.has_door_lock_cluster(proxy)

    def test_no_endpoints_anywhere(self):
        assert not zha.has_door_lock_cluster(object())


class TestDiscovery:
    def test_unknown_model_with_lock_cluster_is_offered(self):
        """Issue #5: a CodePRO whose module reports as NimlyTwist."""
        proxies = {
            "aa:bb": FakeProxy(FakeZigpyDevice("Onesti Products AS", "NimlyTwist"))
        }
        result = asyncio.run(_make_flow(proxies).async_step_user())
        assert "aa:bb" in _offered_devices(result)

    def test_known_model_still_offered(self):
        proxies = {
            "aa:bb": FakeProxy(FakeZigpyDevice("Onesti Products AS", "NimlyCodePRO"))
        }
        result = asyncio.run(_make_flow(proxies).async_step_user())
        assert "aa:bb" in _offered_devices(result)

    def test_foreign_manufacturer_not_offered(self):
        proxies = {"aa:bb": FakeProxy(FakeZigpyDevice("Aqara", "DoorLock v1"))}
        result = asyncio.run(_make_flow(proxies).async_step_user())
        assert result["type"] == "abort"
        assert result["reason"] == "no_devices_found"

    def test_onesti_device_without_lock_cluster_not_offered(self):
        proxies = {
            "aa:bb": FakeProxy(
                FakeZigpyDevice(
                    "Onesti Products AS", "SomeBridge", cluster_ids=(0x0006,)
                )
            )
        }
        result = asyncio.run(_make_flow(proxies).async_step_user())
        assert result["type"] == "abort"
        assert result["reason"] == "no_devices_found"

    def test_already_configured_lock_not_offered_again(self):
        proxies = {
            "aa:bb": FakeProxy(FakeZigpyDevice("Onesti Products AS", "NimlyPRO"))
        }
        result = asyncio.run(
            _make_flow(proxies, existing_ieees=("aa:bb",)).async_step_user()
        )
        assert result["type"] == "abort"
        assert result["reason"] == "no_devices_found"

    def test_ignored_lock_not_offered_again(self):
        """Picking it would abort already_configured with no way forward."""
        proxies = {
            "aa:bb": FakeProxy(FakeZigpyDevice("Onesti Products AS", "NimlyPRO"))
        }
        result = asyncio.run(
            _make_flow(proxies, ignored_ieees=("aa:bb",)).async_step_user()
        )
        assert result["type"] == "abort"
        assert result["reason"] == "no_devices_found"


class TestReplacedAddress:
    """The old module's address comes off our own device and no other.

    Before HA 2026.8 our device and ZHA's could be one shared row, which
    current Home Assistant cannot build. tests_ha has it on minimum.
    """

    OLD, NEW = ("zigbee", "aa:01"), ("zigbee", "aa:02")

    def _drop(self, config_entries):
        updates = {}
        device = types.SimpleNamespace(
            id="device", config_entries=config_entries, connections={self.OLD, self.NEW}
        )
        registry = types.SimpleNamespace(
            devices=[device],
            async_update_device=lambda device_id, **changes: updates.update({device_id: changes}),
        )
        flow = config_flow.OnestiLockConfigFlow()
        flow.hass = types.SimpleNamespace(device_registry=registry)
        flow._drop_replaced_address(types.SimpleNamespace(entry_id="ours"), "AA:02")
        return updates

    def test_our_own_device_loses_the_old_address(self):
        assert self._drop({"ours"}) == {"device": {"new_connections": {self.NEW}}}

    def test_a_row_shared_with_zha_is_left_alone(self):
        assert self._drop({"ours", "zha"}) == {}
