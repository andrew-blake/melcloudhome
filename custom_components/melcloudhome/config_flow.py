"""Config flow for MELCloud Home integration."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.config_entries import ConfigEntry, ConfigFlowResult
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.helpers.selector import (
    BooleanSelector,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api.client import MELCloudHomeClient
from .api.exceptions import (
    ApiError,
    AuthenticationError,
    LoginIncompleteError,
    ServiceUnavailableError,
)
from .const import (
    CONF_DEBUG_MODE,
    CONF_ENABLE_WEBSOCKET,
    DEFAULT_ENABLE_WEBSOCKET,
    DOMAIN,
)

_LOGGER = logging.getLogger(__name__)


class MELCloudHomeConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):  # type: ignore[call-arg]
    """Handle a config flow for MELCloud Home."""

    VERSION = 2

    @staticmethod
    def async_get_options_flow(
        config_entry: ConfigEntry,
    ) -> MELCloudHomeOptionsFlow:
        """Return the options flow handler."""
        return MELCloudHomeOptionsFlow()

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle the initial step."""
        errors: dict[str, str] = {}

        if user_input is not None:
            email = user_input[CONF_EMAIL]
            password = user_input[CONF_PASSWORD]
            debug_mode = user_input.get(CONF_DEBUG_MODE, False)

            # Set unique ID to prevent duplicate accounts
            await self.async_set_unique_id(email.lower())
            self._abort_if_unique_id_configured()

            # Validate credentials by attempting login
            client = None
            try:
                client = MELCloudHomeClient(debug_mode=debug_mode)
                await client.login(email, password)
            except ServiceUnavailableError:
                errors["base"] = "service_unavailable"
            except (LoginIncompleteError, ApiError) as err:
                # Before AuthenticationError: LoginIncompleteError is one too
                _LOGGER.warning("Could not log in to MELCloud Home: %s", err)
                errors["base"] = "cannot_connect"
            except AuthenticationError:
                errors["base"] = "invalid_auth"
            except Exception:
                _LOGGER.exception("Unexpected error logging in to MELCloud Home")
                errors["base"] = "unknown"
            else:
                # Success - create entry with token state
                title = "MELCloud Home (Debug)" if debug_mode else "MELCloud Home"
                return self.async_create_entry(
                    title=title,
                    data={
                        CONF_EMAIL: email,
                        CONF_PASSWORD: password,
                        CONF_DEBUG_MODE: debug_mode,
                        **client.get_token_snapshot(),
                    },
                )
            finally:
                # CRITICAL: Always close the client session to prevent memory leak
                if client is not None:
                    await client.close()

        # Show form
        # Build schema conditionally based on advanced mode
        schema_dict: dict[Any, Any] = {
            vol.Required(CONF_EMAIL): str,
            vol.Required(CONF_PASSWORD): str,
        }

        # Only show debug_mode if user has enabled Advanced Mode in their profile
        if self.show_advanced_options:
            schema_dict[vol.Optional(CONF_DEBUG_MODE, default=False)] = (
                BooleanSelector()
            )

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(schema_dict),
            errors=errors,
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Handle reauth flow when credentials expire.

        This is called automatically by Home Assistant when the coordinator
        raises ConfigEntryAuthFailed (e.g., after power outage causes session expiry).

        Args:
            entry_data: Current config entry data (email, password, debug_mode)

        Returns:
            Flow result that shows reauth confirmation form
        """
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle reauth confirmation and collect new password."""
        return await self._validate_and_update_credentials(
            step_id="reauth_confirm",
            entry=self._get_reauth_entry(),
            user_input=user_input,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle reconfiguration to update credentials."""
        return await self._validate_and_update_credentials(
            step_id="reconfigure",
            entry=self._get_reconfigure_entry(),
            user_input=user_input,
        )

    async def _validate_and_update_credentials(
        self,
        *,
        step_id: str,
        entry: config_entries.ConfigEntry,
        user_input: dict[str, Any] | None,
    ) -> ConfigFlowResult:
        """Validate new credentials and update the config entry.

        Shared implementation for reauth and reconfigure flows.
        """
        errors: dict[str, str] = {}

        if user_input is not None:
            email = entry.data[CONF_EMAIL]
            password = user_input[CONF_PASSWORD]

            client = None
            try:
                client = MELCloudHomeClient()
                await client.login(email, password)
            except ServiceUnavailableError:
                errors["base"] = "service_unavailable"
            except (LoginIncompleteError, ApiError) as err:
                # Before AuthenticationError: LoginIncompleteError is one too
                _LOGGER.warning("Could not log in to MELCloud Home: %s", err)
                errors["base"] = "cannot_connect"
            except AuthenticationError:
                errors["base"] = "invalid_auth"
            else:
                return self.async_update_reload_and_abort(
                    entry,
                    data_updates={
                        CONF_PASSWORD: password,
                        **client.get_token_snapshot(),
                    },
                )
            finally:
                if client is not None:
                    await client.close()

        return self.async_show_form(
            step_id=step_id,
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_PASSWORD): TextSelector(
                        TextSelectorConfig(type=TextSelectorType.PASSWORD)
                    ),
                }
            ),
            description_placeholders={
                "email": entry.data[CONF_EMAIL],
                "name": entry.title,
            },
            errors=errors,
        )


class MELCloudHomeOptionsFlow(config_entries.OptionsFlowWithReload):
    """Handle MELCloud Home options (real-time WebSocket toggle).

    ``OptionsFlowWithReload`` reloads the entry automatically when options
    change, without an update listener (which would also fire on the ``data``
    writes made when refreshed auth tokens are persisted).
    """

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Manage the options."""
        if user_input is not None:
            return self.async_create_entry(data=user_input)

        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Optional(
                        CONF_ENABLE_WEBSOCKET,
                        default=self.config_entry.options.get(
                            CONF_ENABLE_WEBSOCKET, DEFAULT_ENABLE_WEBSOCKET
                        ),
                    ): BooleanSelector(),
                }
            ),
        )
