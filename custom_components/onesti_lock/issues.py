"""What the integration's repair issues have in common."""
from __future__ import annotations

import inspect
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.helpers import issue_registry as ir


def entry_link(entry: ConfigEntry) -> dict[str, Any]:
    """The argument that ties an issue to its entry, for ir.async_create_issue.

    Empty before HA 2026.11, where an issue cannot name its entry.
    """
    if "config_entry_id" in inspect.signature(ir.async_create_issue).parameters:
        return {"config_entry_id": entry.entry_id}
    return {}
