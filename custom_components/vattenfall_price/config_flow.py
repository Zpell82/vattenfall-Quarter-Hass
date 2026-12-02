"""Config flow for Vattenfall Price integration."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.const import CONF_NAME
from homeassistant.core import callback
from homeassistant.helpers.selector import TextSelector, TextSelectorConfig, TextSelectorType

from .api import (
    VattenfallPriceApiClient,
    VattenfallPriceCannotConnectError,
    VattenfallPriceInvalidAuthError,
)
from .const import (
    CONF_BASE_URL,
    CONF_CUSTOMER_ID,
    CONF_PASSWORD,
    CONF_PREMISE_ID,
    CONF_SCAN_INTERVAL,
    DEFAULT_BASE_URL,
    DEFAULT_NAME,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
)

_PASSWORD_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))


class VattenfallPriceConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Vattenfall Price."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialize config flow state."""
        self._pending_data: dict[str, Any] | None = None
        self._premise_options: dict[str, str] = {}

    async def async_step_user(self, user_input: dict[str, Any] | None = None):
        """Handle the initial step."""
        errors: dict[str, str] = {}

        if user_input is not None:
            data = {
                CONF_NAME: user_input.get(CONF_NAME, DEFAULT_NAME).strip() or DEFAULT_NAME,
                CONF_BASE_URL: user_input.get(CONF_BASE_URL, DEFAULT_BASE_URL).strip(),
                CONF_CUSTOMER_ID: user_input[CONF_CUSTOMER_ID].strip(),
                CONF_PASSWORD: user_input[CONF_PASSWORD],
            }

            client = VattenfallPriceApiClient(
                hass=self.hass,
                base_url=data[CONF_BASE_URL],
                customer_id=data[CONF_CUSTOMER_ID],
                password=data[CONF_PASSWORD],
                premise_id="",
            )

            premises: list[dict[str, Any]] = []
            try:
                premises = await client.async_get_premises()
            except VattenfallPriceInvalidAuthError:
                errors["base"] = "invalid_auth"
            except VattenfallPriceCannotConnectError:
                errors["base"] = "cannot_connect"
            except Exception:
                errors["base"] = "unknown"
            finally:
                await client.async_close()

            if not errors:
                if not premises:
                    errors["base"] = "no_premises"
                else:
                    options = {
                        str(premise["id"]): self._premise_label(premise)
                        for premise in premises
                        if premise.get("id")
                    }

                    if not options:
                        errors["base"] = "no_premises"
                    elif len(options) == 1:
                        selected_premise = next(iter(options))
                        return await self._async_create_validated_entry(data, selected_premise)
                    else:
                        self._pending_data = data
                        self._premise_options = options
                        return self.async_show_form(
                            step_id="select_premise",
                            data_schema=vol.Schema(
                                {vol.Required(CONF_PREMISE_ID): vol.In(self._premise_options)}
                            ),
                        )

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_NAME, default=DEFAULT_NAME): str,
                    vol.Required(CONF_BASE_URL, default=DEFAULT_BASE_URL): str,
                    vol.Required(CONF_CUSTOMER_ID): str,
                    vol.Required(CONF_PASSWORD): _PASSWORD_SELECTOR,
                }
            ),
            errors=errors,
        )

    async def async_step_select_premise(self, user_input: dict[str, Any] | None = None):
        """Handle premise selection when account has multiple premises."""
        if self._pending_data is None or not self._premise_options:
            return self.async_abort(reason="no_premises")

        if user_input is not None:
            selected_premise = user_input[CONF_PREMISE_ID]
            data = self._pending_data
            self._pending_data = None
            self._premise_options = {}
            return await self._async_create_validated_entry(data, selected_premise)

        return self.async_show_form(
            step_id="select_premise",
            data_schema=vol.Schema({vol.Required(CONF_PREMISE_ID): vol.In(self._premise_options)}),
        )

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None):
        """Handle reconfiguration for updating credentials."""
        errors: dict[str, str] = {}
        config_entry = self._get_reconfigure_entry()

        if user_input is not None:
            new_password = str(user_input[CONF_PASSWORD]).strip()
            client = VattenfallPriceApiClient(
                hass=self.hass,
                base_url=config_entry.data.get(CONF_BASE_URL, DEFAULT_BASE_URL),
                customer_id=config_entry.data[CONF_CUSTOMER_ID],
                password=new_password,
                premise_id=config_entry.data[CONF_PREMISE_ID],
            )

            try:
                await client.async_get_latest_price_snapshot()
            except VattenfallPriceInvalidAuthError:
                errors["base"] = "invalid_auth"
            except VattenfallPriceCannotConnectError:
                errors["base"] = "cannot_connect"
            except Exception:
                errors["base"] = "unknown"
            finally:
                await client.async_close()

            if not errors:
                self.hass.config_entries.async_update_entry(
                    config_entry,
                    data={**config_entry.data, CONF_PASSWORD: new_password},
                )
                await self.hass.config_entries.async_reload(config_entry.entry_id)
                return self.async_abort(reason="reconfigure_successful")

        return self.async_show_form(
            step_id="reconfigure",
            data_schema=vol.Schema({vol.Required(CONF_PASSWORD): _PASSWORD_SELECTOR}),
            errors=errors,
        )

    async def _async_create_validated_entry(
        self,
        data: dict[str, Any],
        premise_id: str,
    ):
        """Validate selected premise and create config entry."""
        client = VattenfallPriceApiClient(
            hass=self.hass,
            base_url=data[CONF_BASE_URL],
            customer_id=data[CONF_CUSTOMER_ID],
            password=data[CONF_PASSWORD],
            premise_id=premise_id,
        )

        try:
            await client.async_get_latest_price_snapshot()
        except VattenfallPriceInvalidAuthError:
            return self.async_abort(reason="invalid_auth")
        except VattenfallPriceCannotConnectError:
            return self.async_abort(reason="cannot_connect")
        except Exception:
            return self.async_abort(reason="unknown")
        finally:
            await client.async_close()

        unique_id = f"{premise_id}:{data[CONF_BASE_URL]}".lower()
        await self.async_set_unique_id(unique_id)
        self._abort_if_unique_id_configured()

        return self.async_create_entry(
            title=data[CONF_NAME],
            data={
                CONF_BASE_URL: data[CONF_BASE_URL],
                CONF_CUSTOMER_ID: data[CONF_CUSTOMER_ID],
                CONF_PASSWORD: data[CONF_PASSWORD],
                CONF_PREMISE_ID: premise_id,
            },
        )

    @staticmethod
    def _premise_label(premise: dict[str, Any]) -> str:
        """Build a human-readable label for a premise."""
        parts = [premise.get("name"), premise.get("city")]
        label = ", ".join(str(part) for part in parts if part) or str(premise.get("id"))
        if premise.get("gridOwner"):
            label += f" - {premise['gridOwner']}"
        return label

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: config_entries.ConfigEntry):
        """Get options flow for this handler."""
        return VattenfallPriceOptionsFlow(config_entry)


class VattenfallPriceOptionsFlow(config_entries.OptionsFlow):
    """Handle options for Vattenfall Price."""

    def __init__(self, config_entry: config_entries.ConfigEntry) -> None:
        self.config_entry = config_entry

    async def async_step_init(self, user_input: dict[str, Any] | None = None):
        """Manage integration options."""
        errors: dict[str, str] = {}

        if user_input is not None:
            new_password_raw = str(user_input.get(CONF_PASSWORD, "")).strip()
            current_password = self.config_entry.data[CONF_PASSWORD]
            password_to_use = new_password_raw or current_password

            client = VattenfallPriceApiClient(
                hass=self.hass,
                base_url=self.config_entry.data.get(CONF_BASE_URL, DEFAULT_BASE_URL),
                customer_id=self.config_entry.data[CONF_CUSTOMER_ID],
                password=password_to_use,
                premise_id=self.config_entry.data[CONF_PREMISE_ID],
            )

            try:
                await client.async_get_latest_price_snapshot()
            except VattenfallPriceInvalidAuthError:
                errors["base"] = "invalid_auth"
            except VattenfallPriceCannotConnectError:
                errors["base"] = "cannot_connect"
            except Exception:
                errors["base"] = "unknown"
            finally:
                await client.async_close()

            if not errors:
                if password_to_use != current_password:
                    self.hass.config_entries.async_update_entry(
                        self.config_entry,
                        data={**self.config_entry.data, CONF_PASSWORD: password_to_use},
                    )

                options_data = {CONF_SCAN_INTERVAL: int(user_input[CONF_SCAN_INTERVAL])}
                return self.async_create_entry(title="", data=options_data)

        current_interval = self.config_entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)

        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_SCAN_INTERVAL, default=current_interval): vol.All(
                        vol.Coerce(int),
                        vol.Range(min=60, max=3600),
                    ),
                    vol.Optional(CONF_PASSWORD): _PASSWORD_SELECTOR,
                }
            ),
            errors=errors,
        )
