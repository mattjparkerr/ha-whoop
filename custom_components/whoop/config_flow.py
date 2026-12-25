"""Config flow for WHOOP integration."""

from __future__ import annotations

from collections.abc import Mapping
import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import callback
from homeassistant.helpers import aiohttp_client, config_entry_oauth2_flow, selector

from .api import WhoopApiError, WhoopAuthError, async_fetch_profile_with_token
from .const import (
    CONF_INCLUDE_NAPS,
    CONF_SCAN_INTERVAL,
    CONF_TEMP_ENTITY_ID,
    DEFAULT_SCAN_INTERVAL_MINUTES,
    DOMAIN,
    MAX_SCAN_INTERVAL_MINUTES,
    MIN_SCAN_INTERVAL_MINUTES,
    OAUTH2_SCOPES,
)

_LOGGER = logging.getLogger(__name__)


class WhoopOAuth2FlowHandler(
    config_entry_oauth2_flow.AbstractOAuth2FlowHandler, domain=DOMAIN
):
    """Handle a config flow for WHOOP."""

    DOMAIN = DOMAIN
    VERSION = 1

    def __init__(self) -> None:
        """Initialize the config flow."""
        super().__init__()
        self._reauth_entry: ConfigEntry | None = None

    @property
    def logger(self) -> logging.Logger:
        """Return logger."""
        return _LOGGER

    @property
    def extra_authorize_data(self) -> dict[str, Any]:
        """Extra data appended to the OAuth2 authorize URL."""
        return {
            "scope": " ".join(OAUTH2_SCOPES),
        }

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Perform reauth upon an API authentication error."""
        self._reauth_entry = self.hass.config_entries.async_get_entry(
            self.context["entry_id"]
        )
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Confirm reauth dialog."""
        if user_input is None:
            return self.async_show_form(step_id="reauth_confirm")
        return await self.async_step_user()

    async def async_oauth_create_entry(self, data: dict[str, Any]) -> ConfigFlowResult:
        """Create or update a config entry after OAuth2 succeeds."""
        access_token = data["token"]["access_token"]
        session = aiohttp_client.async_get_clientsession(self.hass)

        try:
            profile = await async_fetch_profile_with_token(session, access_token)
        except WhoopAuthError:
            return self.async_abort(reason="oauth_error")
        except WhoopApiError:
            return self.async_abort(reason="cannot_connect")

        user_id = str(profile["user_id"])
        first_name = (profile.get("first_name") or "").strip()
        last_name = (profile.get("last_name") or "").strip()
        full_name = f"{first_name} {last_name}".strip() or f"User {user_id}"
        title = f"WHOOP ({full_name})"

        await self.async_set_unique_id(user_id)

        if self._reauth_entry is not None:
            self._abort_if_unique_id_mismatch(reason="wrong_account")
            return self.async_update_reload_and_abort(
                self._reauth_entry,
                data=data,
            )

        self._abort_if_unique_id_configured()
        return self.async_create_entry(title=title, data=data)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Return the options flow handler."""
        return WhoopOptionsFlowHandler()


class WhoopOptionsFlowHandler(OptionsFlow):
    """Handle WHOOP integration options."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Manage WHOOP options (temperature correlation sensor, polling interval)."""
        if user_input is not None:
            # Clean empty temp_entity_id if cleared by user
            cleaned = dict(user_input)
            if not cleaned.get(CONF_TEMP_ENTITY_ID):
                cleaned.pop(CONF_TEMP_ENTITY_ID, None)
            return self.async_create_entry(title="", data=cleaned)

        current_temp = self.config_entry.options.get(CONF_TEMP_ENTITY_ID)
        current_interval = self.config_entry.options.get(
            CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL_MINUTES
        )
        current_include_naps = self.config_entry.options.get(CONF_INCLUDE_NAPS, False)

        schema_dict: dict[Any, Any] = {}
        if current_temp:
            schema_dict[vol.Optional(CONF_TEMP_ENTITY_ID, default=current_temp)] = (
                selector.EntitySelector(
                    selector.EntitySelectorConfig(
                        domain="sensor",
                        device_class="temperature",
                    )
                )
            )
        else:
            schema_dict[vol.Optional(CONF_TEMP_ENTITY_ID)] = selector.EntitySelector(
                selector.EntitySelectorConfig(
                    domain="sensor",
                    device_class="temperature",
                )
            )

        schema_dict[
            vol.Optional(CONF_SCAN_INTERVAL, default=current_interval)
        ] = selector.NumberSelector(
            selector.NumberSelectorConfig(
                min=MIN_SCAN_INTERVAL_MINUTES,
                max=MAX_SCAN_INTERVAL_MINUTES,
                step=1,
                unit_of_measurement="min",
                mode=selector.NumberSelectorMode.BOX,
            )
        )
        schema_dict[
            vol.Optional(CONF_INCLUDE_NAPS, default=current_include_naps)
        ] = selector.BooleanSelector()

        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(schema_dict),
        )
