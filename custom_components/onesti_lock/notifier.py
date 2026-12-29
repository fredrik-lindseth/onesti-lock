"""Sends the unlock notification to the channels the user chose.

Called from the event listener after the sensor and the event have had
theirs. Each channel gets its own background task, so a slow or broken one
holds up neither the listener, nor the other channels, nor the next event.
There is no queue: two notifications a moment apart may arrive in either
order.

Named notifier because Home Assistant would load a notify.py as this
integration's notify platform.
"""
from __future__ import annotations

import asyncio
import inspect
import logging
from collections.abc import Mapping
from typing import Any
from weakref import WeakKeyDictionary

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import issue_registry as ir

from .const import DOMAIN
from .localize import format_activity
from .notify_rules import (
    CHANNEL_PREFIX,
    Channel,
    NotifySettings,
    build_message,
    parse_settings,
    should_notify,
)

_LOGGER = logging.getLogger(__name__)

ISSUE_CHANNEL_MISSING = "notify_channel_missing"

# How long one channel may take before it is given up on.
SEND_TIMEOUT_S = 30

# NotifyEntityFeature.TITLE. Importing it would make notify a dependency in
# the manifest, for everyone and not only for those who use it.
FEATURE_TITLE = 1

# The channels whose failure has been logged, so it is logged once and not
# again until one got through. Keyed on the entry and weak for the same
# reason as _LOSS_LOGGED in coordinator.py: it has to survive a reload.
_FAILED: WeakKeyDictionary[ConfigEntry, set[Channel]] = WeakKeyDictionary()


@callback
def notify_activity(
    hass: HomeAssistant,
    entry: ConfigEntry,
    strings: Mapping[str, str],
    decoded: Mapping[str, Any],
    *,
    system_lock: bool,
) -> None:
    """Start the notifications for one decoded lock event, if any are due.

    Never raises: this runs inside zigpy's dispatch of the lock's report.
    """
    try:
        settings = parse_settings(entry.options)
        if not should_notify(settings.level, decoded, system_lock=system_lock):
            return
        missing = update_channel_issue(hass, entry)
        channels = [channel for channel in settings.channels if channel not in missing]
        if not channels:
            return
        activity = format_activity(
            strings,
            decoded["action"],
            decoded["source"],
            decoded["user_name"] or strings.get("unknown_user", "Unknown"),
        )
        lock = _lock_name(hass, entry)
        for channel in channels:
            data = build_message(strings, lock, activity, takes_title=_takes_title(hass, channel))
            # On hass and not on the entry: a reload must not cancel the
            # news that the door was opened.
            hass.async_create_background_task(
                _async_send(hass, entry, channel, data),
                f"{DOMAIN} notification to {channel.channel_id}",
            )
    except Exception:
        _LOGGER.exception("Could not start the notifications for a lock event")


async def _async_send(
    hass: HomeAssistant, entry: ConfigEntry, channel: Channel, data: dict[str, str]
) -> None:
    """Send to one channel, and log the first failure in a row."""
    failed = _FAILED.setdefault(entry, set())
    if channel.is_entity and _is_unavailable(hass, channel):
        # Home Assistant skips an unavailable entity without an error.
        _log_failure(failed, channel, "it is unavailable")
        return
    try:
        async with asyncio.timeout(SEND_TIMEOUT_S):
            if channel.is_entity:
                await hass.services.async_call(
                    "notify", "send_message", {"entity_id": channel.channel_id, **data}, blocking=True
                )
            else:
                await hass.services.async_call(
                    "notify", channel.channel_id.removeprefix(CHANNEL_PREFIX), data, blocking=True
                )
    except Exception as err:  # noqa: BLE001 - whatever a notify integration raises
        # The type alone: the text is the integration's own and can quote
        # an address or a token.
        _log_failure(failed, channel, type(err).__name__)
    else:
        failed.discard(channel)


def _log_failure(failed: set[Channel], channel: Channel, reason: str) -> None:
    if channel in failed:
        return
    failed.add(channel)
    _LOGGER.warning(
        "Could not notify %s: %s. Further failures there are not logged until one gets through",
        channel.channel_id,
        reason,
    )


def _is_unavailable(hass: HomeAssistant, channel: Channel) -> bool:
    state = hass.states.get(channel.channel_id)
    return state is not None and state.state == "unavailable"


def _takes_title(hass: HomeAssistant, channel: Channel) -> bool:
    """Whether the title arrives. An entity without the feature drops it silently."""
    if not channel.is_entity:
        return True
    state = hass.states.get(channel.channel_id)
    return state is not None and bool((state.attributes.get("supported_features") or 0) & FEATURE_TITLE)


def _lock_name(hass: HomeAssistant, entry: ConfigEntry) -> str:
    """The lock's device name, the user's own first."""
    for device in dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id):
        if (DOMAIN, entry.entry_id) in device.identifiers:
            return device.name_by_user or device.name or entry.title
    return entry.title


# -- Channels that are not there --


def missing_channels(hass: HomeAssistant, settings: NotifySettings) -> list[Channel]:
    """The chosen channels Home Assistant does not have right now."""
    return [channel for channel in settings.channels if not _exists(hass, channel)]


def _exists(hass: HomeAssistant, channel: Channel) -> bool:
    if channel.is_entity:
        return hass.states.get(channel.channel_id) is not None
    return hass.services.has_service("notify", channel.channel_id.removeprefix(CHANNEL_PREFIX))


def channel_issue_id(entry: ConfigEntry) -> str:
    return f"{ISSUE_CHANNEL_MISSING}_{entry.entry_id}"


@callback
def delete_channel_issue(hass: HomeAssistant, entry: ConfigEntry) -> None:
    ir.async_delete_issue(hass, DOMAIN, channel_issue_id(entry))


@callback
def update_channel_issue(hass: HomeAssistant, entry: ConfigEntry) -> list[Channel]:
    """Raise the repair issue for missing channels, or delete it. Returns the missing.

    Not persistent: Home Assistant's diagnostics download carries the
    placeholders of a persistent issue, and these name someone's phone.
    """
    missing = missing_channels(hass, parse_settings(entry.options))
    if not missing:
        delete_channel_issue(hass, entry)
        return missing
    # From HA 2026.11 an issue can name the entry it belongs to.
    link: dict[str, Any] = {}
    if "config_entry_id" in inspect.signature(ir.async_create_issue).parameters:
        link["config_entry_id"] = entry.entry_id
    ir.async_create_issue(
        hass,
        DOMAIN,
        channel_issue_id(entry),
        is_fixable=False,
        is_persistent=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key=ISSUE_CHANNEL_MISSING,
        translation_placeholders={
            "lock": _lock_name(hass, entry),
            "channels": ", ".join(dict.fromkeys(channel.channel_id for channel in missing)),
        },
        **link,
    )
    return missing
