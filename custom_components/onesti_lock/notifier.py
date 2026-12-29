"""Sends the unlock notification to the channels the user chose.

Called from the event listener after the sensor and the event have had
theirs. Each channel gets its own background task, so a slow or broken one
holds up neither the listener, nor the other channels, nor the next event.
There is no queue: two notifications a moment apart may arrive in either
order. The one wait is for a channel that is not ready while Home Assistant
starts, see _hold.

Named notifier because Home Assistant would load a notify.py as this
integration's notify platform.
"""
from __future__ import annotations

import asyncio
import logging
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any
from weakref import WeakKeyDictionary

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_SERVICE_REGISTERED
from homeassistant.core import CoreState, Event, HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .issues import entry_link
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

# How many notifications one lock can have waiting for Home Assistant to start.
MAX_HELD = 20


@dataclass(frozen=True)
class _Held:
    """A notification for a channel that was not ready during startup."""

    channel: Channel
    lock: str
    activity: str


# Weak and keyed on the entry like _FAILED: ZHA often reloads the entry
# during startup, and the news that the door was opened must survive that.
_HELD: WeakKeyDictionary[ConfigEntry, list[_Held]] = WeakKeyDictionary()

# What stops the listening for missing channels, for the entries that have
# the repair issue. No issue, no listener. Emptied when the entry unloads.
_WATCHES: dict[ConfigEntry, Callable[[], None]] = {}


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
        if not settings.channels:
            return
        starting = hass.state in (CoreState.not_running, CoreState.starting)
        if not starting:
            update_channel_issue(hass, entry)
        activity = format_activity(
            strings,
            decoded["action"],
            decoded["source"],
            decoded["user_name"] or strings.get("unknown_user", "Unknown"),
        )
        lock = _lock_name(hass, entry)
        for channel in settings.channels:
            if starting and not _is_ready(hass, channel):
                _hold(entry, strings, channel, lock, activity)
            else:
                _start_sending(hass, entry, strings, channel, lock, activity)
    except Exception:
        _LOGGER.exception("Could not start the notifications for a lock event")


@callback
def _start_sending(
    hass: HomeAssistant,
    entry: ConfigEntry,
    strings: Mapping[str, str],
    channel: Channel,
    lock: str,
    activity: str,
) -> None:
    if not _exists(hass, channel):
        _log_failure(_FAILED.setdefault(entry, set()), channel, "Home Assistant does not have it")
        return
    data = build_message(strings, lock, activity, takes_title=_takes_title(hass, channel))
    # On hass and not on the entry: a reload must not cancel the news that
    # the door was opened.
    hass.async_create_background_task(
        _async_send(hass, entry, channel, data),
        f"{DOMAIN} notification to {channel.channel_id}",
    )


def _hold(
    entry: ConfigEntry, strings: Mapping[str, str], channel: Channel, lock: str, activity: str
) -> None:
    """Keep a notification until Home Assistant has started.

    Notify actions and entities turn up along the way. The message gets the
    time of the event, since it can arrive minutes after it.
    """
    held = _HELD.setdefault(entry, [])
    if len(held) >= MAX_HELD:
        _log_failure(
            _FAILED.setdefault(entry, set()), channel, "too many are waiting for Home Assistant to start"
        )
        return
    template = strings.get("notification_held", "{activity} at {time}")
    time = dt_util.now().strftime("%H:%M")
    held.append(_Held(channel, lock, template.format(activity=activity, time=time)))


@callback
def send_held(hass: HomeAssistant, entry: ConfigEntry, strings: Mapping[str, str]) -> None:
    """Send what was held during startup, to the channels still chosen."""
    chosen = parse_settings(entry.options).channels
    for held in _HELD.pop(entry, []):
        if held.channel in chosen:
            _start_sending(hass, entry, strings, held.channel, held.lock, held.activity)


@callback
def drop_held(entry: ConfigEntry) -> None:
    """Forget what was held, for an entry that is turned off or removed."""
    _HELD.pop(entry, None)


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


def _is_ready(hass: HomeAssistant, channel: Channel) -> bool:
    """Whether it can be sent to. During startup an entity can be there, unavailable."""
    return _exists(hass, channel) and not (channel.is_entity and _is_unavailable(hass, channel))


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


# -- The channels there are to choose from --


def available_channels(hass: HomeAssistant, chosen: list[Channel]) -> dict[Channel, str]:
    """Every channel Home Assistant has right now, with the name to show for it.

    From some release on, mobile_app gives a phone both an entity and its old
    notify.mobile_app_<name> action. The action is left out then, or each
    phone would be listed twice. Not when one of the entities is disabled,
    since the action is that phone's only way in, and not when the action is
    already chosen, since saving would drop it.
    """
    states = sorted(hass.states.async_all("notify"), key=lambda state: state.name.casefold())
    names = Counter(state.name for state in states)
    channels = {
        Channel(state.entity_id, is_entity=True): (
            state.name if names[state.name] == 1 else f"{state.name} ({state.entity_id})"
        )
        for state in states
    }
    phones = [
        entry
        for entry in er.async_get(hass).entities.values()
        if entry.domain == "notify" and entry.platform == "mobile_app"
    ]
    phones_are_entities = bool(phones) and all(entry.disabled_by is None for entry in phones)
    for service in sorted(hass.services.async_services_for_domain("notify")):
        channel = Channel(f"{CHANNEL_PREFIX}{service}", is_entity=False)
        if service == "send_message" or (
            phones_are_entities and service.startswith("mobile_app_") and channel not in chosen
        ):
            continue
        channels[channel] = channel.channel_id
    return channels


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
def stop_channel_watch(entry: ConfigEntry) -> None:
    """Stop listening for missing channels. The issue stays."""
    if stop := _WATCHES.pop(entry, None):
        stop()


@callback
def _watch_channels(hass: HomeAssistant, entry: ConfigEntry, missing: list[Channel]) -> None:
    """Look again when one of the missing channels turns up."""
    stop_channel_watch(entry)

    @callback
    def _look_again(event: Event[Any]) -> None:
        if missing_channels(hass, parse_settings(entry.options)) != missing:
            update_channel_issue(hass, entry)

    stops: list[Callable[[], None]] = []
    if entities := [channel.channel_id for channel in missing if channel.is_entity]:
        stops.append(async_track_state_change_event(hass, entities, _look_again))
    if len(entities) < len(missing):
        stops.append(hass.bus.async_listen(EVENT_SERVICE_REGISTERED, _look_again))

    def _stop() -> None:
        for stop in stops:
            stop()

    _WATCHES[entry] = _stop


@callback
def delete_channel_issue(hass: HomeAssistant, entry: ConfigEntry) -> None:
    stop_channel_watch(entry)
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
        **entry_link(entry),
    )
    _watch_channels(hass, entry, missing)
    return missing
