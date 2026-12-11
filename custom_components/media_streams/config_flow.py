"""Config flow for Media Streams."""

from __future__ import annotations

from collections.abc import Mapping
import logging
from typing import Any

import voluptuous as vol
from yarl import URL

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.const import (
    CONF_API_KEY,
    CONF_HOST,
    CONF_NAME,
    CONF_PORT,
    CONF_SCAN_INTERVAL,
    CONF_SSL,
    CONF_TOKEN,
    CONF_URL,
    CONF_VERIFY_SSL,
)
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import MediaServerAuthError, MediaServerError, ServerInfo, clean_token, create_client
from .const import (
    CONF_GRACE_PERIOD,
    CONF_SERVER_TYPE,
    DEFAULT_GRACE_PERIOD,
    DEFAULT_PORTS,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    MIN_SCAN_INTERVAL,
    SERVER_LABELS,
    SERVER_TYPE_JELLYFIN,
    SERVER_TYPE_PLEX,
)
from .coordinator import MediaStreamsConfigEntry

_LOGGER = logging.getLogger(__name__)


def _normalise_url(url: str, server_type: str) -> str:
    """Accept '192.168.1.10', 'nas:8096' or a full URL."""
    url = url.strip().rstrip("/")
    if "://" not in url:
        url = f"http://{url}"
    parsed = URL(url)
    if parsed.explicit_port is None and parsed.scheme == "http":
        parsed = parsed.with_port(DEFAULT_PORTS[server_type])
    return str(parsed).rstrip("/")


def _server_schema(
    defaults: Mapping[str, Any], *, include_url: bool = True, token_optional: bool = False
) -> vol.Schema:
    fields: dict[Any, Any] = {}
    if include_url:
        fields[vol.Required(CONF_URL, default=defaults.get(CONF_URL, ""))] = TextSelector(
            TextSelectorConfig(type=TextSelectorType.URL)
        )
    # The saved token is never used as a default: defaults are sent to the browser.
    token_key = vol.Optional(CONF_TOKEN) if token_optional else vol.Required(CONF_TOKEN)
    fields[token_key] = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))
    fields[vol.Optional(CONF_VERIFY_SSL, default=defaults.get(CONF_VERIFY_SSL, True))] = bool
    return vol.Schema(fields)


class MediaStreamsConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialise the flow."""
        self._server_type: str = SERVER_TYPE_PLEX

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: MediaStreamsConfigEntry) -> OptionsFlow:
        """Return the options flow."""
        return MediaStreamsOptionsFlow()

    async def _validate(
        self, server_type: str, data: Mapping[str, Any]
    ) -> tuple[ServerInfo | None, dict[str, str]]:
        try:
            clean_token(data[CONF_TOKEN])
        except MediaServerAuthError:
            return None, {"base": "invalid_auth"}
        client = create_client(
            server_type,
            async_get_clientsession(self.hass, verify_ssl=data.get(CONF_VERIFY_SSL, True)),
            data[CONF_URL],
            data[CONF_TOKEN],
            verify_ssl=data.get(CONF_VERIFY_SSL, True),
        )
        try:
            return await client.async_get_server_info(), {}
        except MediaServerAuthError:
            return None, {"base": "invalid_auth"}
        except MediaServerError as err:
            _LOGGER.debug("Could not connect: %s", err)
            return None, {"base": "cannot_connect"}
        except Exception:
            _LOGGER.exception("Unexpected error while validating the server")
            return None, {"base": "unknown"}

    @staticmethod
    def _title(server_type: str, info: ServerInfo) -> str:
        label = SERVER_LABELS[server_type]
        if label.lower() in info.name.lower():
            return info.name
        return f"{label} {info.name}"

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Pick the server type."""
        return self.async_show_menu(step_id="user", menu_options=[SERVER_TYPE_PLEX, SERVER_TYPE_JELLYFIN])

    async def async_step_plex(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Set up a Plex server."""
        self._server_type = SERVER_TYPE_PLEX
        return await self._async_step_server(user_input)

    async def async_step_jellyfin(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Set up a Jellyfin server."""
        self._server_type = SERVER_TYPE_JELLYFIN
        return await self._async_step_server(user_input)

    async def _async_step_server(self, user_input: dict[str, Any] | None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            data = {
                **user_input,
                CONF_URL: _normalise_url(user_input[CONF_URL], self._server_type),
                CONF_TOKEN: user_input[CONF_TOKEN].strip(),
                CONF_SERVER_TYPE: self._server_type,
            }
            info, errors = await self._validate(self._server_type, data)
            if info:
                await self.async_set_unique_id(info.server_id)
                self._abort_if_unique_id_configured(updates=data)
                return self.async_create_entry(title=self._title(self._server_type, info), data=data)
            user_input = data
        return self.async_show_form(
            step_id=self._server_type,
            data_schema=_server_schema(user_input or {}),
            errors=errors,
            description_placeholders={"default_port": str(DEFAULT_PORTS[self._server_type])},
        )

    async def async_step_import(self, import_data: dict[str, Any]) -> ConfigFlowResult:
        """Migrate a legacy `sensor: - platform: media_streams` YAML entry."""
        server_type = import_data[CONF_SERVER_TYPE]
        scheme = "https" if import_data.get(CONF_SSL) else "http"
        port = import_data.get(CONF_PORT) or DEFAULT_PORTS[server_type]
        data = {
            CONF_SERVER_TYPE: server_type,
            CONF_URL: f"{scheme}://{import_data[CONF_HOST]}:{port}",
            CONF_TOKEN: import_data.get(CONF_API_KEY) or "",
            CONF_VERIFY_SSL: True,
        }
        info, errors = await self._validate(server_type, data)
        if not info:
            return self.async_abort(reason=errors["base"])
        await self.async_set_unique_id(info.server_id)
        self._abort_if_unique_id_configured()
        # Same title as the old sensor name, so entity IDs (and dashboards) keep working.
        title = f"{import_data.get(CONF_NAME) or 'Media Streams'} {SERVER_LABELS[server_type]}"
        return self.async_create_entry(title=title, data=data)

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        """The token stopped working."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for a new token."""
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            data = {**entry.data, **user_input, CONF_TOKEN: user_input[CONF_TOKEN].strip()}
            info, errors = await self._validate(entry.data[CONF_SERVER_TYPE], data)
            if info:
                return self.async_update_reload_and_abort(entry, data=data)
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=_server_schema(entry.data, include_url=False),
            errors=errors,
            description_placeholders={"name": entry.title},
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the address or token."""
        entry = self._get_reconfigure_entry()
        server_type = entry.data[CONF_SERVER_TYPE]
        errors: dict[str, str] = {}
        if user_input is not None:
            data = {
                **entry.data,
                **user_input,
                CONF_URL: _normalise_url(user_input[CONF_URL], server_type),
                # Left blank: keep the saved token.
                CONF_TOKEN: (user_input.get(CONF_TOKEN) or "").strip() or entry.data[CONF_TOKEN],
            }
            info, errors = await self._validate(server_type, data)
            if info:
                await self.async_set_unique_id(info.server_id)
                self._abort_if_unique_id_mismatch(reason="wrong_server")
                return self.async_update_reload_and_abort(entry, data=data)
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=_server_schema(user_input or entry.data, token_optional=True),
            errors=errors,
        )


class MediaStreamsOptionsFlow(OptionsFlow):
    """Polling and smoothing options."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Manage the options."""
        if user_input is not None:
            return self.async_create_entry(
                data={k: int(v) for k, v in user_input.items()}
            )
        options = self.config_entry.options
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_SCAN_INTERVAL,
                        default=options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
                    ): NumberSelector(
                        NumberSelectorConfig(
                            min=MIN_SCAN_INTERVAL,
                            max=300,
                            step=1,
                            unit_of_measurement="s",
                            mode=NumberSelectorMode.BOX,
                        )
                    ),
                    vol.Required(
                        CONF_GRACE_PERIOD,
                        default=options.get(CONF_GRACE_PERIOD, DEFAULT_GRACE_PERIOD),
                    ): NumberSelector(
                        NumberSelectorConfig(
                            min=0, max=600, step=5, unit_of_measurement="s", mode=NumberSelectorMode.BOX
                        )
                    ),
                }
            ),
        )
