"""Set up the scale, then add people to it (one config subentry per person, up to 8)."""

from __future__ import annotations

import asyncio
from datetime import date
import re
from typing import Any

import voluptuous as vol

from homeassistant.components.bluetooth import (
    BluetoothServiceInfoBleak,
    async_discovered_service_info,
)
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    ConfigSubentryFlow,
    OptionsFlow,
    SubentryFlowResult,
)
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    DateSelector,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .const import CONF_DATA_DIR, CONF_PIN, CONF_SLOT, DOMAIN, SUBENTRY_PERSON
from .protocol import MAX_USERS, SERVICE_WEIGHT_SCALE

PIN_RE = re.compile(r"^\d{4}$")


def looks_like_bf500(info: BluetoothServiceInfoBleak) -> bool:
    name = (info.name or "").upper().replace(" ", "")
    return "BF500" in name or SERVICE_WEIGHT_SCALE in (info.service_uuids or [])


class BF500ConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        self._discovery: BluetoothServiceInfoBleak | None = None
        self._found: dict[str, str] = {}

    async def async_step_bluetooth(
        self, discovery_info: BluetoothServiceInfoBleak
    ) -> ConfigFlowResult:
        await self.async_set_unique_id(discovery_info.address)
        self._abort_if_unique_id_configured()
        if not looks_like_bf500(discovery_info):
            return self.async_abort(reason="not_supported")
        self._discovery = discovery_info
        self.context["title_placeholders"] = {"name": discovery_info.name or "BF 500"}
        return await self.async_step_bluetooth_confirm()

    async def async_step_bluetooth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        assert self._discovery is not None
        name = self._discovery.name or "BF 500"
        if user_input is not None:
            return self.async_create_entry(
                title="Beurer BF 500", data={CONF_ADDRESS: self._discovery.address}
            )
        self._set_confirm_only()
        return self.async_show_form(
            step_id="bluetooth_confirm",
            description_placeholders={"name": name, "address": self._discovery.address},
        )

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            address = user_input[CONF_ADDRESS]
            await self.async_set_unique_id(address, raise_on_progress=False)
            self._abort_if_unique_id_configured()
            return self.async_create_entry(title="Beurer BF 500", data={CONF_ADDRESS: address})

        configured = self._async_current_ids(include_ignore=False)
        for info in async_discovered_service_info(self.hass, connectable=True):
            if info.address in configured or info.address in self._found:
                continue
            if looks_like_bf500(info):
                self._found[info.address] = f"{info.name or 'Unbekannt'} ({info.address})"
        if not self._found:
            return self.async_abort(reason="no_devices_found")
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema({vol.Required(CONF_ADDRESS): vol.In(self._found)}),
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return BF500OptionsFlow()

    @classmethod
    @callback
    def async_get_supported_subentry_types(
        cls, config_entry: ConfigEntry
    ) -> dict[str, type[ConfigSubentryFlow]]:
        return {SUBENTRY_PERSON: PersonSubentryFlow}


class BF500OptionsFlow(OptionsFlow):
    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        current = self.config_entry.options.get(CONF_DATA_DIR, "")
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {vol.Optional(CONF_DATA_DIR, description={"suggested_value": current}): str}
            ),
        )


def _pin_field() -> TextSelector:
    return TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))


class PersonSubentryFlow(ConfigSubentryFlow):
    """Add a person: either a slot that already exists on the scale, or a brand-new one."""

    def __init__(self) -> None:
        self._register: dict[str, Any] = {}
        self._task: asyncio.Task[int] | None = None
        self._slot: int | None = None
        self._error: str = ""

    def _used_slots(self, ignore: str | None = None) -> set[int]:
        return {
            int(sub.data[CONF_SLOT])
            for key, sub in self._get_entry().subentries.items()
            if sub.subentry_type == SUBENTRY_PERSON and key != ignore
        }

    def _used_names(self, ignore: str | None = None) -> set[str]:
        return {
            sub.title.strip().casefold()
            for key, sub in self._get_entry().subentries.items()
            if sub.subentry_type == SUBENTRY_PERSON and key != ignore
        }

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        if len(self._used_slots()) >= MAX_USERS:
            return self.async_abort(reason="all_slots_used")
        return self.async_show_menu(step_id="user", menu_options=["existing", "register"])

    # -- a slot that already exists on the scale -----------------------------------------------

    async def async_step_existing(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        free = [i for i in range(1, MAX_USERS + 1) if i not in self._used_slots()]
        errors: dict[str, str] = {}
        if user_input is not None:
            name = user_input[CONF_NAME].strip()
            slot = int(user_input[CONF_SLOT])
            pin = user_input[CONF_PIN].strip()
            if not name:
                errors[CONF_NAME] = "name_required"
            elif name.casefold() in self._used_names():
                errors[CONF_NAME] = "name_taken"
            if slot not in free:
                errors[CONF_SLOT] = "slot_taken"
            if not PIN_RE.match(pin):
                errors[CONF_PIN] = "invalid_pin"
            if not errors:
                return self.async_create_entry(
                    title=name, data={CONF_SLOT: slot, CONF_PIN: pin}, unique_id=f"slot_{slot}"
                )
        schema = vol.Schema(
            {
                vol.Required(CONF_NAME): str,
                vol.Required(CONF_SLOT, default=str(free[0])): SelectSelector(
                    SelectSelectorConfig(
                        options=[str(i) for i in free], mode=SelectSelectorMode.DROPDOWN
                    )
                ),
                vol.Required(CONF_PIN): _pin_field(),
            }
        )
        return self.async_show_form(
            step_id="existing",
            data_schema=self.add_suggested_values_to_schema(schema, user_input),
            errors=errors,
        )

    # -- create a new slot on the scale (experimental) ----------------------------------------

    async def async_step_register(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            name = user_input[CONF_NAME].strip()
            pin = user_input[CONF_PIN].strip()
            if not name:
                errors[CONF_NAME] = "name_required"
            elif name.casefold() in self._used_names():
                errors[CONF_NAME] = "name_taken"
            if not PIN_RE.match(pin):
                errors[CONF_PIN] = "invalid_pin"
            try:
                birth = date.fromisoformat(user_input["birth_date"])
                if not 1900 <= birth.year <= date.today().year:
                    raise ValueError
            except (KeyError, ValueError):
                errors["birth_date"] = "invalid_date"
            if not errors:
                self._register = {
                    CONF_NAME: name,
                    CONF_PIN: pin,
                    "birth": (birth.year, birth.month, birth.day),
                    "female": user_input["gender"] == "female",
                    "height": int(user_input["height"]),
                }
                return await self.async_step_register_run()
        schema = vol.Schema(
            {
                vol.Required(CONF_NAME): str,
                vol.Required(CONF_PIN): _pin_field(),
                vol.Required("birth_date"): DateSelector(),
                vol.Required("gender"): SelectSelector(
                    SelectSelectorConfig(
                        options=["male", "female"],
                        translation_key="gender",
                        mode=SelectSelectorMode.LIST,
                    )
                ),
                vol.Required("height", default=175): NumberSelector(
                    NumberSelectorConfig(min=100, max=230, step=1, unit_of_measurement="cm",
                                         mode=NumberSelectorMode.BOX)
                ),
            }
        )
        return self.async_show_form(
            step_id="register",
            data_schema=self.add_suggested_values_to_schema(schema, user_input),
            errors=errors,
        )

    async def async_step_register_run(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        if self._task is None:
            coordinator = self._get_entry().runtime_data
            reg = self._register
            self._task = self.hass.async_create_task(
                coordinator.async_register_user(
                    int(reg[CONF_PIN]), reg["birth"], reg["female"], reg["height"]
                )
            )
        if not self._task.done():
            return self.async_show_progress(
                step_id="register_run",
                progress_action="wait_for_scale",
                progress_task=self._task,
            )
        try:
            self._slot = self._task.result()
        except TimeoutError:
            self._error = "Die Waage hat sich nicht gemeldet."
            return self.async_show_progress_done(next_step_id="register_failed")
        except Exception as err:  # noqa: BLE001
            self._error = str(err) or type(err).__name__
            return self.async_show_progress_done(next_step_id="register_failed")
        return self.async_show_progress_done(next_step_id="register_done")

    async def async_step_register_done(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        assert self._slot is not None
        if self._slot in self._used_slots():
            # The scale handed out a slot Home Assistant already has someone on: the scale's
            # slots and ours disagree. Never put a second person on the same slot.
            return self.async_abort(
                reason="slot_conflict", description_placeholders={"slot": str(self._slot)}
            )
        return self.async_create_entry(
            title=self._register[CONF_NAME],
            data={CONF_SLOT: self._slot, CONF_PIN: self._register[CONF_PIN]},
            unique_id=f"slot_{self._slot}",
        )

    async def async_step_register_failed(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        return self.async_abort(
            reason="register_failed", description_placeholders={"error": self._error}
        )

    # -- change name or PIN (the slot stays: another slot is another person) --------------------

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        subentry = self._get_reconfigure_subentry()
        errors: dict[str, str] = {}
        if user_input is not None:
            name = user_input[CONF_NAME].strip()
            pin = user_input[CONF_PIN].strip()
            if not name:
                errors[CONF_NAME] = "name_required"
            elif name.casefold() in self._used_names(ignore=subentry.subentry_id):
                errors[CONF_NAME] = "name_taken"
            if not PIN_RE.match(pin):
                errors[CONF_PIN] = "invalid_pin"
            if not errors:
                return self.async_update_and_abort(
                    self._get_entry(),
                    subentry,
                    title=name,
                    data={CONF_SLOT: subentry.data[CONF_SLOT], CONF_PIN: pin},
                )
        schema = vol.Schema(
            {vol.Required(CONF_NAME): str, vol.Required(CONF_PIN): _pin_field()}
        )
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(
                schema, user_input or {CONF_NAME: subentry.title, CONF_PIN: subentry.data[CONF_PIN]}
            ),
            description_placeholders={"slot": str(subentry.data[CONF_SLOT])},
            errors=errors,
        )
