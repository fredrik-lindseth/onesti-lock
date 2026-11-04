"""Which config entries a device registry row belongs to, on every registry shape.

The rows are stand-ins with only the attributes each Home Assistant release
has: config_entries alone before 2026.8, config_entry_id next to it from
2026.8, and is_composite_device from 2026.10.
"""

from __future__ import annotations

from types import SimpleNamespace

from .conftest import load_component_module

zha_mod = load_component_module("zha")


class _SingleEntryRow:
    """A 2026.10 row, where reading config_entries logs a deprecation warning."""

    config_entry_id = "ours"
    is_composite_device = False

    @property
    def config_entries(self):
        raise AssertionError("config_entries read on a single-entry row")


def test_a_single_entry_row_is_read_through_config_entry_id():
    assert zha_mod.device_config_entry_ids(_SingleEntryRow()) == {"ours"}


def test_a_composite_row_reports_every_entry_it_spans():
    """The rebuilt composite row has one config_entry_id but spans several entries."""
    device = SimpleNamespace(
        config_entry_id="ours", is_composite_device=True, config_entries={"zha", "ours"}
    )
    assert zha_mod.device_config_entry_ids(device) == {"zha", "ours"}


def test_a_composite_row_before_is_composite_device_still_reports_the_union():
    """2026.8 and 2026.9 rebuild composite rows too, but cannot say so.

    config_entries is the only public place the union is kept there, and it
    does not warn before 2026.10, so it is what is read.
    """
    device = SimpleNamespace(config_entry_id="ours", config_entries={"zha", "ours"})
    assert zha_mod.device_config_entry_ids(device) == {"zha", "ours"}


def test_a_split_row_before_is_composite_device_is_its_own_entry():
    device = SimpleNamespace(config_entry_id="ours", config_entries={"ours"})
    assert zha_mod.device_config_entry_ids(device) == {"ours"}


def test_a_merged_row_before_ha_2026_8_belongs_to_every_entry():
    """A merged row from before the split belongs to ZHA and to us at once."""
    device = SimpleNamespace(config_entries={"zha", "ours"})
    assert zha_mod.device_config_entry_ids(device) == {"zha", "ours"}
