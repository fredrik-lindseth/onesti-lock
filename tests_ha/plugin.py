"""The Home Assistant test plugin's helpers, from whichever plugin is installed.

ha-current runs on pytest-homeassistant, which Home Assistant publishes
itself. ha-minimum stays on pytest-homeassistant-custom-component, the only
one of the two with a release for the HA version hacs.json promises. The
modules below exist under the same names in both, so a test imports them
from here and runs on either target.
"""

from __future__ import annotations

try:
    from pytest_homeassistant.common import (
        MockConfigEntry,
        MockEntityPlatform,
        MockModule,
        async_capture_events,
        async_fire_time_changed,
        async_mock_restore_state_shutdown_restart,
        async_mock_service,
        mock_integration,
        mock_platform,
        mock_restore_cache_with_extra_data,
    )
    from pytest_homeassistant.components.diagnostics import get_diagnostics_for_config_entry
except ModuleNotFoundError as err:
    # Only a missing plugin means the other target. A module missing inside
    # an installed one is a break to see, not to fall back from.
    if err.name != "pytest_homeassistant":
        raise
    from pytest_homeassistant_custom_component.common import (
        MockConfigEntry,
        MockEntityPlatform,
        MockModule,
        async_capture_events,
        async_fire_time_changed,
        async_mock_restore_state_shutdown_restart,
        async_mock_service,
        mock_integration,
        mock_platform,
        mock_restore_cache_with_extra_data,
    )
    from pytest_homeassistant_custom_component.components.diagnostics import get_diagnostics_for_config_entry

__all__ = [
    "MockConfigEntry",
    "MockEntityPlatform",
    "MockModule",
    "async_capture_events",
    "async_fire_time_changed",
    "async_mock_restore_state_shutdown_restart",
    "async_mock_service",
    "get_diagnostics_for_config_entry",
    "mock_integration",
    "mock_platform",
    "mock_restore_cache_with_extra_data",
]
