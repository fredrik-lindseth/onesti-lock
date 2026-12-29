"""What to notify about, and with which words. No Home Assistant imports.

The settings are one dict in the entry options (CONF_NOTIFY in const.py),
read anew for every event, so a change holds from the next one on without a
reload. Sending is in notifier.py.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from .const import (
    ACTION_LOCK,
    ACTION_UNLOCK,
    CONF_NOTIFY,
    CONF_NOTIFY_ENTITIES,
    CONF_NOTIFY_LEVEL,
    CONF_NOTIFY_SERVICES,
    NOTIFY_LEVEL_ALL,
    NOTIFY_LEVEL_CREDENTIAL,
    NOTIFY_LEVEL_DEFAULT,
    NOTIFY_LEVELS,
)

CHANNEL_PREFIX = "notify."

# The two kinds of channel in Channel.key.
_ENTITY = "entity"
_ACTION = "action"


@dataclass(frozen=True)
class Channel:
    """Somewhere to send: a notify entity, or a notify action.

    Both are called notify.<name>, and one name can be both, so the kind is
    part of which channel it is.
    """

    channel_id: str
    is_entity: bool

    @property
    def key(self) -> str:
        """The channel as one string, for the list in the options flow."""
        return f"{_ENTITY if self.is_entity else _ACTION}:{self.channel_id}"

    @classmethod
    def from_key(cls, key: str) -> Channel:
        kind, _, channel_id = key.partition(":")
        return cls(channel_id, is_entity=kind == _ENTITY)


@dataclass(frozen=True)
class NotifySettings:
    """The user's choice. No channels means off; there is no other switch."""

    entities: tuple[str, ...] = ()
    services: tuple[str, ...] = ()
    level: str = NOTIFY_LEVEL_DEFAULT

    @property
    def channels(self) -> list[Channel]:
        return [
            *(Channel(channel_id, is_entity=True) for channel_id in self.entities),
            *(Channel(channel_id, is_entity=False) for channel_id in self.services),
        ]


def _channel_ids(stored: Any) -> tuple[str, ...]:
    """The usable ids in a stored list, each once."""
    if not isinstance(stored, list | tuple):
        return ()
    return tuple(
        dict.fromkeys(
            item
            for item in stored
            if isinstance(item, str) and item.startswith(CHANNEL_PREFIX) and item != CHANNEL_PREFIX
        )
    )


def parse_settings(options: Mapping[str, Any]) -> NotifySettings:
    """The settings in entry.options, whatever is or is not there.

    A level this release does not know becomes the default rather than
    silence: a missed notification is the worse mistake.
    """
    stored = options.get(CONF_NOTIFY)
    if not isinstance(stored, Mapping):
        return NotifySettings()
    level = stored.get(CONF_NOTIFY_LEVEL)
    return NotifySettings(
        entities=_channel_ids(stored.get(CONF_NOTIFY_ENTITIES)),
        services=_channel_ids(stored.get(CONF_NOTIFY_SERVICES)),
        level=level if level in NOTIFY_LEVELS else NOTIFY_LEVEL_DEFAULT,
    )


def stored_settings(channels: Iterable[Channel], level: str) -> dict[str, Any]:
    """What parse_settings reads back, as it is kept in entry.options."""
    chosen = list(channels)
    return {
        CONF_NOTIFY_ENTITIES: [channel.channel_id for channel in chosen if channel.is_entity],
        CONF_NOTIFY_SERVICES: [channel.channel_id for channel in chosen if not channel.is_entity],
        CONF_NOTIFY_LEVEL: level,
    }


def should_notify(level: str, decoded: Mapping[str, Any], *, system_lock: bool) -> bool:
    """Whether a decoded event is one this level asks for.

    system_lock is events.is_system_lock(): auto-lock and the echo of our own
    wake. It only silences locking. The door coming unlocked is notified
    about whatever did it.
    """
    action = decoded["action"]
    if action == ACTION_UNLOCK:
        return level != NOTIFY_LEVEL_CREDENTIAL or decoded["user_slot"] is not None
    if action == ACTION_LOCK:
        return level == NOTIFY_LEVEL_ALL and not system_lock
    return False


def build_message(
    strings: Mapping[str, str], lock: str, activity: str, *, takes_title: bool
) -> dict[str, str]:
    """The notification: the lock as title, the activity sentence as message.

    A channel that takes no title gets the lock's name in the message, or
    two locks could not be told apart.
    """
    # Not capitalize(), which lowers the rest of the name too.
    sentence = activity[:1].upper() + activity[1:]
    if takes_title:
        return {"title": lock, "message": sentence}
    template = strings.get("notification_with_lock", "{lock}: {activity}")
    return {"message": template.format(lock=lock, activity=sentence)}
