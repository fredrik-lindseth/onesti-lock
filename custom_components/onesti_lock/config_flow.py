"""Config flow and options flow for Onesti Lock."""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Coroutine, Mapping
from typing import TYPE_CHECKING, Any, NamedTuple

from homeassistant.config_entries import (
    SOURCE_IGNORE,
    ConfigEntryState,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import callback
from homeassistant.data_entry_flow import AbortFlow
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
)

from . import notifier, pin_rules, slot_state
from .const import (
    CONF_IEEE,
    CONF_MODEL,
    CONF_NOTIFY,
    CONF_NOTIFY_LEVEL,
    CONF_RESERVED_SLOTS,
    DOMAIN,
    MAX_SLOTS,
    NOTIFY_LEVELS,
    PIN_CLEARED,
    RESERVED_SLOTS_MAX,
    RESERVED_SLOTS_MIN,
    SUPPORTED_MODELS,
)
from .coordinator import OPTION_CAPABILITIES
from .localize import (
    async_get_strings,
    format_pin_status,
    format_reserved_slot_row,
    format_slot_row,
)
from .notify_rules import Channel, parse_settings, stored_settings
from .redact import redact_digits
from .slot_target import SlotTarget, same_address
from .zha import (
    Delivery,
    SendOutcome,
    device_config_entry_ids,
    is_zha_loaded,
    iter_onesti_locks,
)

# From HA 2026.10 the schema engine is probatio, which HA installs as
# `voluptuous` in sys.modules at startup, and the flow and service
# signatures are typed with probatio's classes. HA 2025.6 has no probatio,
# so the runtime import stays voluptuous and only mypy sees the real name.
if TYPE_CHECKING:
    import probatio as vol

    from .coordinator import OnestiConfigEntry, OnestiCoordinator
else:
    import voluptuous as vol

_LOGGER = logging.getLogger(__name__)

# The one list in the notifications form, for entities and actions alike.
FIELD_CHANNELS = "channels"
FIELD_USERS = "users"


class _FormError(NamedTuple):
    """A failed write as its form shows it: the error key and its placeholders."""

    key: str
    # {status} for the lock_rejected texts, {first} and {last} for a slot out
    # of range. Given to every form that can show a write error, since the
    # frontend fills an error's placeholders from the form's
    # description_placeholders.
    placeholders: dict[str, str]
    # The Set PIN field the error belongs to, or the form as a whole.
    field: str = "base"


# The errors of a write whose lock is gone. The dialog ends there, since a form
# would be about another module.
_LOCK_GONE = ("lock_gone", "lock_gone_sent")


class OnestiLockConfigFlow(ConfigFlow, domain=DOMAIN):
    """Config flow for Onesti Lock."""

    VERSION = 2
    MINOR_VERSION = 4

    # Set by async_step_integration_discovery, read by the confirmation step.
    _discovered_ieee: str = ""
    _discovered_model: str = ""

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: OnestiConfigEntry) -> OptionsFlow:
        return OnestiLockOptionsFlow()

    def _create_lock_entry(self, ieee: str, model: str) -> ConfigFlowResult:
        """The entry for one lock, however the flow got to it."""
        return self.async_create_entry(
            title=f"Onesti Lock ({ieee[-8:]})",
            data={CONF_IEEE: ieee, CONF_MODEL: model},
            options={"slots": {}},
        )

    def _locks_on_offer(
        self, skip_entry_id: str | None = None, *, offer_ignored: bool = False
    ) -> dict[str, str]:
        """{ieee: model} for the Onesti locks in ZHA no config entry owns.

        skip_entry_id leaves one entry's own lock in the list, which the
        reconfigure step needs: the entry being pointed somewhere else
        must not rule out the lock it points at today.

        offer_ignored keeps the locks an Ignore entry holds. Reconfigure
        wants them, because it removes that entry before taking the
        address. The user step does not: choosing one there ends in
        already_configured with no hint that the way out is to unignore.
        """
        taken: set[str | None] = set()
        for entry in self._async_current_entries(include_ignore=True):
            if entry.entry_id == skip_entry_id:
                continue
            if entry.source == SOURCE_IGNORE:
                # An ignored entry carries no data, only the unique id.
                if not offer_ignored:
                    taken.add(entry.unique_id)
                continue
            taken.add(entry.data.get(CONF_IEEE))
        locks: dict[str, str] = {}
        for ieee_str, model in iter_onesti_locks(self.hass):
            if model not in SUPPORTED_MODELS:
                _LOGGER.warning(
                    "Unrecognized Onesti model %r, offering it anyway. "
                    "Please report the model string on GitHub",
                    model,
                )
            if ieee_str not in taken:
                locks[ieee_str] = model
        return locks

    @staticmethod
    def _device_labels(locks: Mapping[str, str]) -> dict[str, str]:
        """The picker's options: the model and the address, per lock."""
        return {ieee: f"{model} ({ieee})" for ieee, model in locks.items()}

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Handle user step: select a Nimly lock from ZHA."""
        if not is_zha_loaded(self.hass):
            return self.async_abort(reason="zha_not_found")

        locks = self._locks_on_offer()
        if not locks:
            return self.async_abort(reason="no_devices_found")

        errors: dict[str, str] = {}
        if user_input is not None:
            ieee = user_input["device"]
            await self.async_set_unique_id(ieee)
            self._abort_if_unique_id_configured()
            # Home Assistant validates the submitted value against the
            # schema of the form that was shown, so a lock ZHA lost
            # meanwhile still passes vol.In and is missing from the list
            # recomputed above. Asking for it again is the answer; reading
            # it out of the list would be a KeyError. After the unique id
            # check, so a lock that gained an entry instead still aborts
            # already_configured.
            model = locks.get(ieee)
            if model is None:
                errors["device"] = "device_gone"
            else:
                return self._create_lock_entry(ieee, model)

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {vol.Required("device"): vol.In(self._device_labels(locks))}
            ),
            errors=errors,
        )

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Point an existing entry at another Connect Module.

        The module (ZMNC010) is an accessory, and a replacement brings a
        new IEEE address for the same door. Everything the integration
        stores, the slot names and their PIN status, belongs to the lock
        rather than to the module, so the entry follows the new address
        and keeps its options. The entities come along too: they are
        keyed on the config entry, not on the address.
        """
        if not is_zha_loaded(self.hass):
            return self.async_abort(reason="zha_not_found")

        entry = self._get_reconfigure_entry()
        locks = self._locks_on_offer(skip_entry_id=entry.entry_id, offer_ignored=True)
        if not locks:
            return self.async_abort(reason="no_devices_found")

        errors: dict[str, str] = {}
        if user_input is not None:
            ieee = user_input["device"]
            # Not _abort_if_unique_id_configured: this entry's own unique
            # id is the one being set, and that is not a collision. Only
            # another entry holding the address is, which the list above
            # already leaves out unless that entry appeared meanwhile.
            for other in self._async_current_entries():
                if other.entry_id != entry.entry_id and other.data.get(CONF_IEEE) == ieee:
                    return self.async_abort(reason="already_configured")
            # The module left ZHA between the form and the submit. See
            # async_step_user: the schema still accepts it, so the list
            # has to be asked rather than indexed.
            model = locks.get(ieee)
            if model is None:
                errors["device"] = "device_gone"
            else:
                # raise_on_progress=False: pairing the new module is what
                # the user did to get here, and that put a Discovered card
                # for the same address on screen. The default would abort
                # reconfigure with already_in_progress and leave only the
                # card, which is a second entry for the same door.
                await self.async_set_unique_id(ieee, raise_on_progress=False)
                await self._clear_the_way_for(ieee)
                self._drop_replaced_address(entry, ieee)
                return self._update_and_abort(entry, ieee, model)

        # Prefilled with the module in use, where ZHA still has it: a
        # module that is gone is exactly the case this step is for.
        current = entry.data.get(CONF_IEEE)
        field = (
            vol.Required("device", default=current)
            if current in locks
            else vol.Required("device")
        )
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=vol.Schema({field: vol.In(self._device_labels(locks))}),
            description_placeholders={"ieee": str(current)},
            errors=errors,
        )

    @callback
    def _update_and_abort(
        self, entry: OnestiConfigEntry, ieee: str, model: str
    ) -> ConfigFlowResult:
        """Point the entry at the module and let a reload pick it up.

        A loaded entry has the update listener in __init__.py, which owns
        the reload: it compares the data with what the setup was built
        from, so picking the module already in use reloads nothing.
        Reloading from here as well is what HA 2026.12 stops allowing.

        An entry that is not loaded has no listener. That is the usual
        case here, waiting in setup retry for a module that is gone, so
        the flow reloads it itself, changed or not: a user who re-paired
        the same module and picked it again expects the lock back now,
        not after the backoff. Only the recoverable states are reloaded,
        since unloading an entry in any other state (a failed migration
        or unload, a setup or unload under way) raises OperationNotAllowed
        in the reload task.

        async_update_entry rather than async_update_and_abort, which the
        config flow only gained after 2025.6, the minimum in hacs.json.

        What the old module said about its limits goes, so that the new one
        is asked. The slots stay, see async_step_reconfigure.
        """
        options = dict(entry.options)
        if not same_address(ieee, entry.data[CONF_IEEE]):
            options.pop(OPTION_CAPABILITIES, None)
        self.hass.config_entries.async_update_entry(
            entry,
            unique_id=ieee,
            title=f"Onesti Lock ({ieee[-8:]})",
            data={**entry.data, CONF_IEEE: ieee, CONF_MODEL: model},
            options=options,
        )
        if entry.state is not ConfigEntryState.LOADED and entry.state.recoverable:
            self.hass.config_entries.async_schedule_reload(entry.entry_id)
        return self.async_abort(reason="reconfigure_successful")

    @callback
    def _drop_replaced_address(self, entry: OnestiConfigEntry, ieee: str) -> None:
        """Take the replaced module's address off our device.

        async_get_or_create only ever merges connections, so without this
        the device would carry both addresses for good: the reload right
        after adds the new one, and nothing removes the old. Below HA
        2026.8 a zigbee connection is unique across the whole registry,
        so the stale one also means our device owns an address that the
        old module takes with it wherever it is paired next.

        Only our own row is touched. Below 2026.8 the registry may have
        merged our device with ZHA's, and on that row the connection is
        ZHA's own to keep.
        """
        registry = dr.async_get(self.hass)
        # async_entries_for_config_entry rather than async_get_device,
        # which HA 2026.9 deprecated: identifiers are no longer unique
        # across config entries.
        for device in dr.async_entries_for_config_entry(registry, entry.entry_id):
            if device_config_entry_ids(device) != {entry.entry_id}:
                # A row this entry shares is the merged one, and the
                # connection on it is ZHA's own to keep.
                continue
            kept = {
                connection
                for connection in device.connections
                if connection[0] != dr.CONNECTION_ZIGBEE or connection[1] == ieee.lower()
            }
            if kept != device.connections:
                registry.async_update_device(device.id, new_connections=kept)

    async def _clear_the_way_for(self, ieee: str) -> None:
        """Free the address this entry is about to take.

        Two things hold it after the new module has paired with ZHA: the
        discovery flow that pairing started, whose card sits under
        Discovered, and an entry from pressing Ignore on that card. Home
        Assistant lets a second entry end up with the same unique id and
        only logs an error asking for a bug report, so whatever holds the
        address goes before the entry takes it.
        """
        for flow in self._async_in_progress(
            include_uninitialized=True, match_context={"unique_id": ieee}
        ):
            self.hass.config_entries.flow.async_abort(flow["flow_id"])
        for other in self._async_current_entries(include_ignore=True):
            if other.source == SOURCE_IGNORE and other.unique_id == ieee:
                await self.hass.config_entries.async_remove(other.entry_id)

    async def async_step_integration_discovery(
        self, discovery_info: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """A lock ZHA knows about that no entry owns yet.

        Started from __init__.py whenever ZHA gains a device, so the second
        lock shows up as Discovered instead of having to be added by hand.
        The first one cannot: Home Assistant does not load a custom
        integration that has no config entry.

        The IEEE is the unique id, the same one the user step sets, so a
        lock that is already set up or that the user pressed Ignore on is
        aborted here and never asked about again.
        """
        ieee = str(discovery_info[CONF_IEEE])
        await self.async_set_unique_id(ieee)
        self._abort_if_unique_id_configured()

        self._discovered_ieee = ieee
        self._discovered_model = str(discovery_info.get(CONF_MODEL) or "")
        # What the Discovered card is titled, through config.flow_title.
        self.context["title_placeholders"] = {
            "model": self._discovered_model,
            "ieee": ieee,
        }
        return await self.async_step_discovery_confirm()

    async def async_step_discovery_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask before setting up a discovered lock."""
        if user_input is not None:
            return self._create_lock_entry(self._discovered_ieee, self._discovered_model)

        self._set_confirm_only()
        return self.async_show_form(
            step_id="discovery_confirm",
            description_placeholders={
                "model": self._discovered_model,
                "ieee": self._discovered_ieee,
            },
        )


class _SlotSelector(NumberSelector):
    """A number field that leaves the check to the step.

    The base class refuses a number outside min and max itself, with an
    English "Value 60.0 is too large", and reads true as 1. The step refuses
    both with a translated text that names the range.
    """

    def __call__(self, data: Any) -> Any:
        """Take anything, unconverted."""
        return data


class _WholeNumber(vol.Coerce):  # type: ignore[type-arg]  # not generic on HA 2025.6
    """vol.Coerce(int), but 1.9 and true are refused instead of read as 1.

    A subclass because Home Assistant draws the field from the validator, and
    knows Coerce(int) as a whole number.
    """

    def __init__(self) -> None:
        super().__init__(int)

    def __call__(self, value: Any) -> int:
        """The number, or vol.Invalid."""
        try:
            return pin_rules.whole_number(value)
        except ValueError as err:
            raise vol.Invalid(str(err)) from None


class OnestiLockOptionsFlow(OptionsFlow):
    """Options flow for Onesti Lock: PIN code management UI.

    set_pin and clear_pin each keep their own input, task and pending error,
    so a failure on one path never feeds the other. All of it is instance
    state: HA builds one flow object per open dialog, and two dialogs must
    not see each other's input.
    """

    def __init__(self) -> None:
        super().__init__()
        # The module the entry pointed at when the menu opened. The rest of the
        # dialog is about that one.
        self._ieee: str | None = None
        self._set_pin_input: dict[str, Any] | None = None
        # The slot as the confirm step last showed it.
        self._set_pin_shown: SlotTarget | None = None
        self._set_pin_task: asyncio.Task[_FormError | None] | None = None
        self._set_pin_error: _FormError | None = None
        self._clear_pin_input: dict[str, Any] | None = None
        self._clear_pin_task: asyncio.Task[_FormError | None] | None = None
        self._clear_pin_error: _FormError | None = None
        # The slots as the open form lists them, and the one that was picked.
        self._clear_pin_offered: dict[str, SlotTarget] = {}
        self._clear_pin_seen: SlotTarget | None = None
        self._forget_offered: dict[str, SlotTarget] = {}

    # -- Helpers --

    def _coordinator(self, failed: _FormError | None = None) -> OnestiCoordinator:
        """The coordinator of the lock this dialog was opened for.

        Ends the dialog with a reason when there is none. The lock can be
        reloaded, removed or given another module while the dialog stands
        open, and Home Assistant has runtime_data only on a loaded entry.
        Steps call this after their last await, so it still holds when they
        use what it returns.

        failed is a write that came back with an error. That is then the
        reason, since the form that would have shown it cannot be.
        """
        entry: OnestiConfigEntry | None = self.hass.config_entries.async_get_entry(self.handler)
        if entry is None or (
            self._ieee is not None and not same_address(entry.data[CONF_IEEE], self._ieee)
        ):
            ended = _FormError("lock_gone", {})
        elif entry.state is not ConfigEntryState.LOADED:
            ended = _FormError("lock_not_loaded", {})
        else:
            return entry.runtime_data
        reason = failed or ended
        raise AbortFlow(reason.key, reason.placeholders)

    def _pin_length_placeholders(self) -> dict[str, str]:
        """{min} and {max} for the set_pin texts, from the lock's reported range."""
        low, high = pin_rules.pin_length_range(self._coordinator().lock_capabilities)
        return {"min": str(low), "max": str(high)}

    def _set_pin_range(self) -> tuple[int, int]:
        """First and last slot the Set PIN form takes."""
        coordinator = self._coordinator()
        return coordinator.first_user_slot(), coordinator.max_user_slot()

    def _build_set_pin_schema(self, suggested: dict[str, Any] | None) -> vol.Schema:
        """Build set_pin form schema, optionally pre-filling values.

        The slot starts empty. Any number filled in for the user could be a
        slot with a code Home Assistant has not seen used.
        """
        first, last = self._set_pin_range()
        schema = vol.Schema(
            {
                vol.Required("slot"): _SlotSelector(
                    NumberSelectorConfig(min=first, max=last, step=1, mode=NumberSelectorMode.BOX)
                ),
                vol.Required("name"): str,
                vol.Required("code"): str,
            }
        )
        if suggested:
            schema = self.add_suggested_values_to_schema(schema, suggested)
        return schema

    def _set_pin_errors(self, user_input: Mapping[str, Any]) -> dict[str, str]:
        """Field errors for a submitted set_pin form, empty when it can be sent."""
        errors: dict[str, str] = {}
        first, last = self._set_pin_range()
        try:
            in_range = first <= pin_rules.whole_number(user_input["slot"]) <= last
        except ValueError:
            in_range = False
        if not in_range:
            errors["slot"] = "invalid_pin_slot"
        if not pin_rules.is_valid_pin(user_input["code"], self._coordinator().lock_capabilities):
            errors["code"] = "invalid_pin"
        return errors

    async def _show_set_pin_form(
        self,
        suggested: dict[str, Any] | None = None,
        errors: dict[str, str] | None = None,
        error_placeholders: Mapping[str, str] | None = None,
    ) -> ConfigFlowResult:
        """The set_pin form, with the slots we know of and what we cannot know."""
        strings = await async_get_strings(self.hass, self.hass.config.language)
        coordinator = self._coordinator()
        first, last = self._set_pin_range()
        known = ", ".join(
            f"{slot} {coordinator.get_slot(slot)['name']}".rstrip()
            for slot in coordinator.known_slots()
            if first <= slot <= last
        )
        # Both texts name the range: slots outside it can be known too, and the
        # form must not read as if they were not.
        if known:
            known_slots = strings.get(
                "slots_known", "Known slots from {first} to {last}: {slots}"
            ).format(first=first, last=last, slots=known)
        else:
            known_slots = strings.get("slots_none_known_in_range", "").format(first=first, last=last)
        capacity_unknown = pin_rules.reported_pin_users(coordinator.lock_capabilities) is None
        return self.async_show_form(
            step_id="set_pin",
            data_schema=self._build_set_pin_schema(suggested),
            errors=errors or {},
            # Always sent, not only with an error: the frontend fills the
            # ranges in the error texts from the form's placeholders.
            description_placeholders={
                **self._pin_length_placeholders(),
                "first": str(first),
                "last": str(last),
                "known_slots": known_slots,
                "capacity_unknown": strings.get("set_pin_capacity_unknown", "") if capacity_unknown else "",
                **(error_placeholders or {}),
            },
        )

    def _slot_row(self, strings: Mapping[str, str], slot: int, *, bold: bool = False) -> str:
        """One slot with its name and PIN status, for the slot lists.

        bold marks the name of a user slot with a PIN, where the text is
        Markdown. A master slot we know nothing about shows no status.
        """
        coordinator = self._coordinator()
        slot_data = coordinator.get_slot(slot)
        name, pin = slot_data["name"], slot_data["pin"]
        if slot < coordinator.first_user_slot():
            label = format_reserved_slot_row(strings, slot, name)
            known = slot_state.is_known(slot_data)
            return f"{label} {format_pin_status(strings, pin)}" if known else label
        if bold and name and slot_data["has_pin"]:
            name = f"**{name}**"
        return format_slot_row(strings, slot, name, pin)

    def _start_write(
        self, write: Coroutine[Any, Any, _FormError | None]
    ) -> asyncio.Task[_FormError | None]:
        """Run a PIN write so that closing the dialog cannot interrupt it.

        HA cancels the progress task when the dialog closes. By then the
        command may have reached the lock, and cancelling before the save
        would leave storage describing the old code. The write therefore runs
        as its own task, logs its own outcome, and the progress task only
        waits for it through asyncio.shield.
        """
        write_task = self.hass.async_create_task(write)

        async def wait_for_write() -> _FormError | None:
            return await asyncio.shield(write_task)

        return self.hass.async_create_task(wait_for_write())

    async def _write(
        self, action: str, slot: int, write: Coroutine[Any, Any, SendOutcome]
    ) -> _FormError | None:
        """Await a coordinator write and log how it went.

        Returns the form error, or None on success. The log line is the
        only trace of the outcome once the dialog is gone. It carries the
        slot, never the PIN code.
        """
        # Not self.config_entry, which raises once the entry is removed.
        entry_id = self.handler
        try:
            outcome = await write
        except TimeoutError:
            _LOGGER.warning("Timeout %s on slot %s for %s", action, slot, entry_id)
            return _FormError("lock_unreachable", {})
        except pin_rules.LockGoneError as err:
            _LOGGER.warning("Stopped %s on slot %s for %s: %s", action, slot, entry_id, err)
            return _FormError("lock_gone_sent" if err.sent else "lock_gone", {})
        except (
            pin_rules.SlotOutOfRangeError,
            pin_rules.InvalidPinError,
            pin_rules.SlotChangedError,
        ) as err:
            # Something changed while the write waited its turn.
            _LOGGER.warning("Nothing sent when %s for %s: %s", action, entry_id, err)
            if isinstance(err, pin_rules.SlotOutOfRangeError):
                limits = {"first": str(err.first), "last": str(err.last)}
                return _FormError("invalid_pin_slot", limits, "slot")
            if isinstance(err, pin_rules.InvalidPinError):
                return _FormError("invalid_pin", {}, "code")
            return _FormError("slot_changed", {})
        except Exception as err:
            # No traceback and a redacted message: the transport promises
            # never to raise, and if it breaks that promise the error may
            # quote the command params, PIN included.
            _LOGGER.error(
                "Unexpected error %s on slot %s for %s: %s: %s",
                action,
                slot,
                entry_id,
                type(err).__name__,
                redact_digits(err),
            )
            return _FormError("unknown", {})
        key = outcome.error_key
        if key is None:
            _LOGGER.debug("Finished %s on slot %s for %s", action, slot, entry_id)
            return None
        if outcome.delivery is Delivery.UNREACHED:
            _LOGGER.warning("Lock did not confirm %s on slot %s for %s", action, slot, entry_id)
            return _FormError(key, {})
        _LOGGER.warning(
            "Lock refused %s on slot %s for %s with status %s",
            action,
            slot,
            entry_id,
            outcome.status_text,
        )
        return _FormError(key, {"status": outcome.status_text})

    @staticmethod
    def _task_error(task: asyncio.Task[_FormError | None]) -> _FormError | None:
        """The form error a finished write task left, or None on success."""
        if task.cancelled():
            # Only the write itself being cancelled gets here, which happens
            # when HA shuts down under it.
            return _FormError("unknown", {})
        return task.result()

    @callback
    def async_remove(self) -> None:
        """Say so when the dialog closes while a write is still running."""
        for action, task in (
            ("setting PIN", self._set_pin_task),
            ("clearing PIN", self._clear_pin_task),
        ):
            if task is not None and not task.done():
                _LOGGER.info(
                    "Options dialog for %s closed while %s; the command keeps "
                    "running and its result is logged",
                    self.handler,
                    action,
                )

    # -- Main menu --

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Main menu: choose action, or say that the lock is not running.

        A lock that is missing from ZHA leaves the entry in SETUP_RETRY.
        """
        self._ieee = self._coordinator().ieee

        return self.async_show_menu(
            step_id="init",
            menu_options=[
                "set_pin",
                "clear_pin",
                "name_slot",
                "forget_slot",
                "view_slots",
                "notifications",
                "settings",
            ],
        )

    # -- Set PIN: form → confirm, if the slot is taken → progress → result --

    async def async_step_set_pin(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Set a PIN code: show form, validate, ask or start the write."""
        # Returning from a failed progress step: show the error with the input
        # preserved. Checked before user_input, since HA can route back here
        # with submitted input still attached (see async_step_clear_pin). After
        # a confirmation that input is the confirm step's empty form.
        if self._set_pin_error:
            error = self._set_pin_error
            self._set_pin_error = None
            if error.key in _LOCK_GONE:
                return self.async_abort(reason=error.key)
            self._coordinator(_FormError("set_pin_failed", {}))
            return await self._show_set_pin_form(
                self._set_pin_input, {error.field: error.key}, error.placeholders
            )
        if user_input is None:
            return await self._show_set_pin_form()
        if errors := self._set_pin_errors(user_input):
            return await self._show_set_pin_form(user_input, errors)
        self._set_pin_input = {
            **user_input,
            "slot": pin_rules.whole_number(user_input["slot"]),
            "name": user_input["name"].strip(),
        }
        return await self.async_step_set_pin_confirm()

    async def async_step_set_pin_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask before replacing what a slot holds, or go straight on.

        The dialog can stand open for as long as the user likes, so everything
        is read again on submit. Only what the user was shown is confirmed: a
        slot that has changed since is shown once more.
        """
        inp = self._set_pin_input
        assert inp is not None
        if user_input is not None and (range_errors := self._set_pin_errors(inp)):
            return await self._show_set_pin_form(inp, range_errors)

        slot = inp["slot"]
        strings = await async_get_strings(self.hass, self.hass.config.language)
        coordinator = self._coordinator()
        current = coordinator.slot_to_replace(slot, inp["name"])
        if current is None or (user_input is not None and current == self._set_pin_shown):
            # Checked once more when the write's turn comes.
            self._set_pin_shown = coordinator.slot_target(slot)
            return await self.async_step_set_pin_progress()

        self._set_pin_shown = current
        return self.async_show_form(
            step_id="set_pin_confirm",
            data_schema=vol.Schema({}),
            errors={} if user_input is None else {"base": "slot_changed"},
            description_placeholders={"slot_status": self._slot_row(strings, slot)},
        )

    async def async_step_set_pin_progress(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show a spinner while set_pin runs, then route on its outcome.

        HA runs this step again once the progress task finishes, so the step
        itself has to notice that the task is done and move the flow on.
        """
        if not self._set_pin_task:
            inp = self._set_pin_input
            assert inp is not None
            slot = inp["slot"]
            self._set_pin_task = self._start_write(
                self._write(
                    "setting PIN",
                    slot,
                    self._coordinator().set_pin(
                        slot, inp["name"], inp["code"], seen=self._set_pin_shown
                    ),
                )
            )

        if not self._set_pin_task.done():
            return self.async_show_progress(
                step_id="set_pin_progress",
                progress_action="set_pin_progress",
                progress_task=self._set_pin_task,
            )

        task = self._set_pin_task
        self._set_pin_task = None
        self._set_pin_error = self._task_error(task)
        if self._set_pin_error:
            # The form step shows the error with the input preserved.
            return self.async_show_progress_done(next_step_id="set_pin")
        return self.async_show_progress_done(next_step_id="set_pin_done")

    async def async_step_set_pin_done(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Finish the flow after the lock accepted the PIN."""
        self._set_pin_input = None
        # Read now, not when the dialog opened: the coordinator has saved this
        # write, and any other flow's or service's that finished meanwhile.
        return self.async_create_entry(data=self.config_entry.options)

    # -- Clear PIN: form → progress → result --

    async def async_step_clear_pin(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Clear a PIN code: show form, start background task."""
        errors: dict[str, str] = {}
        # A failed attempt goes before user_input: when the task finishes within
        # the submit itself, HA routes progress_done back here with the submitted
        # input still attached, and it must not start another send. It goes
        # before everything else that can end the dialog too. The code may still
        # open the door, and that must not be lost behind an empty list.
        error = self._clear_pin_error
        self._clear_pin_error = None
        if error and error.key in _LOCK_GONE:
            return self.async_abort(reason=error.key)

        strings = await async_get_strings(self.hass, self.hass.config.language)
        # Every known user slot but the ones already cleared. A named slot of
        # unknown status is offered as such: it may hold only a tag or a
        # fingerprint, but it may also hold a code set on the keypad, which
        # could otherwise not be cleared here before someone used it. Reserved
        # master slots are never offered, since the coordinator refuses them.
        coordinator = self._coordinator(error)
        first = coordinator.first_user_slot()
        active_slots = {}
        offered = {}
        for i in coordinator.known_slots():
            target = coordinator.slot_target(i)
            slot_data = target.seen
            if i >= first and slot_data["pin"] != PIN_CLEARED:
                offered[str(i)] = target
                active_slots[str(i)] = format_slot_row(
                    strings, i, slot_data["name"], slot_data["pin"]
                )

        if not active_slots:
            if error:
                return self.async_abort(
                    reason=error.key, description_placeholders=error.placeholders
                )
            # The slot that was picked is no longer among them.
            return self.async_abort(reason="slot_changed" if user_input else "no_active_slots")

        suggested: dict[str, Any] | None = None
        error_placeholders: dict[str, str] = {}
        if error:
            errors["base"] = error.key
            error_placeholders = error.placeholders
            # A slot that is no longer a choice cannot be filled in either.
            if self._clear_pin_input and self._clear_pin_input["slot"] in active_slots:
                suggested = self._clear_pin_input
        elif user_input is not None:
            # As the form showed the slot, not as it is now.
            self._clear_pin_seen = self._clear_pin_offered[user_input["slot"]]
            self._clear_pin_input = user_input
            return await self.async_step_clear_pin_progress()

        self._clear_pin_offered = offered
        schema = vol.Schema(
            {vol.Required("slot"): vol.In(active_slots)}
        )
        if suggested:
            schema = self.add_suggested_values_to_schema(schema, suggested)

        return self.async_show_form(
            step_id="clear_pin",
            data_schema=schema,
            errors=errors,
            description_placeholders=error_placeholders,
        )

    async def async_step_clear_pin_progress(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show a spinner while clear_pin runs, then route on its outcome.

        Same shape as async_step_set_pin_progress.
        """
        if not self._clear_pin_task:
            inp = self._clear_pin_input
            assert inp is not None
            slot = int(inp["slot"])
            # clear_pin, not clear_slot: the name stays, as the step text says.
            self._clear_pin_task = self._start_write(
                self._write(
                    "clearing PIN",
                    slot,
                    self._coordinator().clear_pin(slot, seen=self._clear_pin_seen),
                )
            )

        if not self._clear_pin_task.done():
            return self.async_show_progress(
                step_id="clear_pin_progress",
                progress_action="clear_pin_progress",
                progress_task=self._clear_pin_task,
            )

        task = self._clear_pin_task
        self._clear_pin_task = None
        self._clear_pin_error = self._task_error(task)
        if self._clear_pin_error:
            return self.async_show_progress_done(next_step_id="clear_pin")
        return self.async_show_progress_done(next_step_id="clear_pin_done")

    async def async_step_clear_pin_done(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Finish the flow after the lock cleared the PIN."""
        self._clear_pin_input = None
        # Read now, for the same reason as in async_step_set_pin_done.
        return self.async_create_entry(data=self.config_entry.options)

    # -- Name slot (for RFID, fingerprint, etc.) --

    async def async_step_name_slot(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Assign a name to any slot (for RFID tags, fingerprints, etc.)."""
        coordinator = self._coordinator()
        errors: dict[str, str] = {}
        suggested: dict[str, Any] | None = None
        if user_input is not None:
            slot = user_input["slot"]
            # Same range set_name enforces. Names never reach the lock, so
            # master slots can be named too (issue #6).
            if not 0 <= slot < MAX_SLOTS:
                errors["slot"] = "invalid_slot"
                suggested = user_input
            else:
                # An empty name removes it, and a slot left with neither name
                # nor PIN is dropped from storage. That is the only way to
                # unname a reserved slot and keep its PIN status, since
                # clear_slot refuses those and forget_slot drops both.
                await coordinator.set_slot_name(slot, user_input.get("name", "").strip())
                return self.async_create_entry(data=self.config_entry.options)

        schema = vol.Schema(
            {
                vol.Required("slot"): _WholeNumber(),
                vol.Optional("name", default=""): str,
            }
        )
        if suggested:
            schema = self.add_suggested_values_to_schema(schema, suggested)

        return self.async_show_form(
            step_id="name_slot",
            data_schema=schema,
            errors=errors,
        )

    # -- Forget slot --

    async def async_step_forget_slot(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Drop what Home Assistant has stored about a slot. Sends nothing.

        The only way to get rid of a master slot whose code has been used,
        since those are never cleared from here.
        """
        strings = await async_get_strings(self.hass, self.hass.config.language)
        coordinator = self._coordinator()
        errors: dict[str, str] = {}
        if user_input is not None:
            slot = user_input["slot"]
            try:
                coordinator.forget_slot(int(slot), seen=self._forget_offered[slot])
            except pin_rules.SlotChangedError:
                errors["base"] = "slot_changed"
            else:
                return self.async_create_entry(data=self.config_entry.options)

        known = {str(i): self._slot_row(strings, i) for i in coordinator.known_slots()}
        if not known:
            return self.async_abort(reason="no_known_slots")
        self._forget_offered = {i: coordinator.slot_target(int(i)) for i in known}
        schema = vol.Schema({vol.Required("slot"): vol.In(known)})
        if user_input is not None:
            schema = self.add_suggested_values_to_schema(schema, user_input)
        return self.async_show_form(step_id="forget_slot", data_schema=schema, errors=errors)

    # -- View slots --

    async def async_step_view_slots(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """View current slot status, shown as description text."""
        strings = await async_get_strings(self.hass, self.hass.config.language)
        coordinator = self._coordinator()
        first = coordinator.first_user_slot()
        # Reserved master slots first, all of them: they cannot be written from
        # here, but a name on them is what events show for the master user.
        lines = [self._slot_row(strings, i, bold=True) for i in range(first)]
        # Then the user slots that have a sensor.
        known = [i for i in coordinator.known_slots() if i >= first]
        lines.extend(self._slot_row(strings, i, bold=True) for i in known)
        if not known:
            lines.append(
                strings.get("slots_none_known", "No user slot has a name or a known PIN code.")
            )

        # Return to menu
        if user_input is not None:
            return await self.async_step_init()

        return self.async_show_form(
            step_id="view_slots",
            description_placeholders={"slot_status": "\n".join(lines)},
            data_schema=vol.Schema({}),
        )

    # -- Notifications --

    def _user_label(self, strings: Mapping[str, str], slot: int) -> str:
        coordinator = self._coordinator()
        if name := coordinator.get_slot(slot)["name"]:
            return strings.get("slot_label", "Slot {slot}: {name}").format(slot=slot, name=name)
        return coordinator.get_slot_name(slot)

    async def async_step_notifications(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Where to send the unlock notification, about what and about whom."""
        coordinator = self._coordinator()
        if user_input is not None:
            # The next event is sent to the new channels, and what the repair
            # issue said about the old ones no longer applies.
            notifier.delete_channel_issue(self.hass, self.config_entry)
            return self.async_create_entry(
                data={
                    **self.config_entry.options,
                    CONF_NOTIFY: stored_settings(
                        map(Channel.from_key, user_input.get(FIELD_CHANNELS, [])),
                        user_input[CONF_NOTIFY_LEVEL],
                        map(int, user_input.get(FIELD_USERS, [])),
                    ),
                }
            )

        settings = parse_settings(self.config_entry.options)
        available = notifier.available_channels(self.hass, settings.channels)
        strings = await async_get_strings(self.hass, self.hass.config.language)
        # A suggestion and not a default: a default would come back when the
        # user empties the list. A channel that is gone is left out of it, as
        # the form refuses a value the list does not have.
        chosen = [channel.key for channel in settings.channels if channel in available]
        # A chosen slot stays in the list after it is forgotten. Left out, it
        # would go when the form is saved, and an empty list means everyone.
        users = sorted({*coordinator.known_slots(), *settings.slots})
        return self.async_show_form(
            step_id="notifications",
            data_schema=vol.Schema(
                {
                    vol.Optional(
                        FIELD_CHANNELS, description={"suggested_value": chosen}
                    ): SelectSelector(
                        SelectSelectorConfig(
                            options=[
                                SelectOptionDict(value=channel.key, label=label)
                                for channel, label in available.items()
                            ],
                            multiple=True,
                        )
                    ),
                    vol.Required(CONF_NOTIFY_LEVEL, default=settings.level): SelectSelector(
                        SelectSelectorConfig(
                            options=list(NOTIFY_LEVELS), translation_key="notify_level"
                        )
                    ),
                    vol.Optional(
                        FIELD_USERS, description={"suggested_value": [str(slot) for slot in settings.slots]}
                    ): SelectSelector(
                        SelectSelectorConfig(
                            options=[
                                SelectOptionDict(value=str(slot), label=self._user_label(strings, slot))
                                for slot in users
                            ],
                            multiple=True,
                        )
                    ),
                }
            ),
            description_placeholders={
                "no_channels": "" if available else strings.get("notify_no_channels", "")
            },
        )

    # -- Settings --

    async def async_step_settings(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Per-lock settings: how many slots from 0 up are master codes."""
        coordinator = self._coordinator()
        if user_input is not None:
            # Merged into the existing options, which also hold slot data.
            return self.async_create_entry(
                data={
                    **self.config_entry.options,
                    CONF_RESERVED_SLOTS: user_input[CONF_RESERVED_SLOTS],
                }
            )

        return self.async_show_form(
            step_id="settings",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_RESERVED_SLOTS,
                        default=coordinator.first_user_slot(),
                    ): vol.All(
                        _WholeNumber(),
                        vol.Range(min=RESERVED_SLOTS_MIN, max=RESERVED_SLOTS_MAX),
                    ),
                }
            ),
        )
