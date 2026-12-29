"""A repair issue names its config entry only where Home Assistant can take it.

tests_ha sees one side of this per Home Assistant version, so both are here.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from .conftest import load_component_module

issues = load_component_module("issues")


def _before_2026_11(hass, domain, issue_id, *, severity): ...


def _from_2026_11(hass, domain, issue_id, *, config_entry_id=None, severity): ...


@pytest.mark.parametrize(
    ("create_issue", "expected"), [(_before_2026_11, {}), (_from_2026_11, {"config_entry_id": "abc"})]
)
def test_the_entry_is_named_where_home_assistant_takes_it(monkeypatch, create_issue, expected) -> None:
    monkeypatch.setattr(issues.ir, "async_create_issue", create_issue)
    assert issues.entry_link(SimpleNamespace(entry_id="abc")) == expected
