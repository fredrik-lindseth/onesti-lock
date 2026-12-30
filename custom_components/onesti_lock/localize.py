"""Runtime string localization for Onesti Lock.

Sensor states and options-flow labels are built in Python and never pass
through HA's translation layer, so we resolve them ourselves against the
server language (hass.config.language). The strings live in the "common"
section of translations/<lang>.json so translators only have one place to
look, and we read those files directly rather than going through
async_get_translations, whose handling of categories beyond the documented
ones is not specified for custom integrations.

The section is "common" because hassfest rejects any top-level key that is
not in HA's strings schema, and "common" is the one free-form section there:
slug keys, string values, placeholders allowed. HA caches the section like
any other category, but nothing in HA looks up component.onesti_lock.common
keys, so this module is their only reader.
"""
from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from types import MappingProxyType

from homeassistant.core import HomeAssistant

from .const import DOMAIN, PIN_CLEARED, PIN_SET, PIN_UNKNOWN, PIN_USED

DEFAULT_LANGUAGE = "en"
RUNTIME_SECTION = "common"

# The cache is per language and shared by every entry and options flow, so
# it belongs to the HA instance, not to one entry's runtime_data. It is the
# integration's only hass.data key.
DATA_RUNTIME_STRINGS = f"{DOMAIN}_runtime_strings"

# HA uses "nb" for bokmål; map the other Norwegian codes onto it so
# nynorsk and legacy "no" users do not silently fall back to English.
_LANGUAGE_ALIASES = {"no": "nb", "nn": "nb"}

# What to call each PIN state in a slot list: the key in the common section,
# and the English text if the files cannot be read.
_PIN_STATUS = {
    PIN_SET: ("slot_status_pin_active", "(PIN active)"),
    PIN_USED: ("slot_status_pin_used", "(PIN used on the lock)"),
    PIN_CLEARED: ("slot_status_no_pin", "(no PIN)"),
    PIN_UNKNOWN: ("slot_status_pin_unknown", "(PIN status unknown)"),
}

_TRANSLATIONS_DIR = Path(__file__).parent / "translations"


def normalize_language(language: str | None) -> str:
    """Reduce an HA language code to a file we might have on disk."""
    if not language:
        return DEFAULT_LANGUAGE
    lang = language.lower().replace("_", "-").split("-")[0]
    return _LANGUAGE_ALIASES.get(lang, lang)


def load_strings(language: str | None) -> dict[str, str]:
    """Read runtime strings for a language, merged over English defaults.

    Blocking file IO: call via async_get_strings, never from the event loop.
    Merging over English means a key missing from one language degrades to
    English instead of raising at state-write time.
    """
    merged = _read_section(DEFAULT_LANGUAGE)
    lang = normalize_language(language)
    if lang != DEFAULT_LANGUAGE:
        merged.update(_read_section(lang))
    return merged


def _read_section(language: str) -> dict[str, str]:
    path = _TRANSLATIONS_DIR / f"{language}.json"
    try:
        with path.open(encoding="utf-8") as file:
            return dict(json.load(file).get(RUNTIME_SECTION, {}))
    except (OSError, ValueError):
        # A missing or malformed file must not take the integration down;
        # English is read first, so the worst case is an empty overlay.
        return {}


async def async_get_strings(hass: HomeAssistant, language: str | None) -> Mapping[str, str]:
    """Load runtime strings off the event loop, cached per language.

    The cached mapping is shared by every config entry, the coordinator
    and the options flow, so it is wrapped read-only: one in-place write
    would poison every consumer in the HA instance at once. A writer gets
    an immediate TypeError at the write site instead.
    """
    cache: dict[str, Mapping[str, str]] = hass.data.setdefault(DATA_RUNTIME_STRINGS, {})
    lang = normalize_language(language)
    if lang not in cache:
        cache[lang] = MappingProxyType(
            await hass.async_add_executor_job(load_strings, lang)
        )
    return cache[lang]


def format_activity(
    strings: Mapping[str, str], action: str, source: str, user_name: str
) -> str:
    """Render the activity sensor state as a full sentence.

    Full sentences per (action, source) instead of verb + suffix
    composition, because composition does not survive translation
    (word order differs between languages).
    """
    template = strings.get(f"{action}_{source}")
    if template is None:
        # Unknown action byte from firmware we have not seen yet
        return strings.get("activity_unknown", "Unknown activity")
    return template.format(name=user_name)


def format_slot_label(strings: Mapping[str, str], slot: int, name: str) -> str:
    """Render "Slot {slot}: {name}" in the server language.

    Every options-flow label for a slot goes through here, so the English
    fallback for a missing template lives in one place.
    """
    return strings.get("slot_label", "Slot {slot}: {name}").format(slot=slot, name=name)


def format_pin_status(strings: Mapping[str, str], pin: str) -> str:
    """Render one of the PIN_* states, for example "(PIN active)"."""
    key, fallback = _PIN_STATUS[pin]
    return strings.get(key, fallback)


def format_slot_row(strings: Mapping[str, str], slot: int, name: str, pin: str) -> str:
    """Render "Slot 5: Kari (PIN active)", or "Slot 5 (PIN active)" unnamed."""
    if name:
        label = format_slot_label(strings, slot, name)
    else:
        label = strings.get("slot_fallback_name", "Slot {slot}").format(slot=slot)
    return f"{label} {format_pin_status(strings, pin)}"


def format_reserved_slot_row(
    strings: Mapping[str, str], slot: int, name: str
) -> str:
    """Render one reserved master slot, without its PIN status.

    A named slot reads "Slot 1: Kari (master)". An unnamed one reads
    "Slot 1: Master" rather than falling back to the "Slot {slot}" name the
    activity sensor uses, which would print the slot number twice.
    """
    if not name:
        return format_slot_label(strings, slot, strings.get("slot_fallback_master", "Master"))
    master = strings.get("slot_status_master", "(master)")
    return f"{format_slot_label(strings, slot, name)} {master}"
