"""Config flow."""

from __future__ import annotations

from unittest.mock import patch

import voluptuous as vol

from homeassistant.config_entries import SOURCE_IMPORT, SOURCE_USER
from homeassistant.const import CONF_SCAN_INTERVAL, CONF_TOKEN, CONF_URL, CONF_VERIFY_SSL
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from custom_components.media_streams.const import CONF_GRACE_PERIOD, CONF_SERVER_TYPE, DOMAIN

from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from .conftest import JELLYFIN_URL, PLEX_URL

PLEX_ROOT = {"MediaContainer": {"machineIdentifier": "plex-machine-id", "friendlyName": "NAS"}}
JF_INFO = {"Id": "jf-server-id", "ServerName": "Basement", "Version": "10.11.2"}


def _no_setup():
    return patch("custom_components.media_streams.async_setup_entry", return_value=True)


async def test_plex_user_flow(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    """Set up Plex from a bare host name."""
    aioclient_mock.get(f"{PLEX_URL}/", json=PLEX_ROOT)
    aioclient_mock.get(f"{PLEX_URL}/status/sessions", json={"MediaContainer": {"size": 0}})

    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.MENU
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "plex"})
    assert result["step_id"] == "plex"
    with _no_setup():
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_URL: "plex.local", CONF_TOKEN: "t", CONF_VERIFY_SSL: True}
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Plex NAS"
    assert result["data"][CONF_URL] == PLEX_URL
    assert result["data"][CONF_SERVER_TYPE] == "plex"
    assert result["result"].unique_id == "plex-machine-id"


async def test_jellyfin_errors_then_success(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Bad token shows an error, and the form can be retried."""
    aioclient_mock.get(f"{JELLYFIN_URL}/System/Info", status=401)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "jellyfin"})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_URL: JELLYFIN_URL, CONF_TOKEN: "bad", CONF_VERIFY_SSL: True}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "invalid_auth"}

    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{JELLYFIN_URL}/System/Info", json=JF_INFO)
    with _no_setup():
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_URL: JELLYFIN_URL, CONF_TOKEN: "good", CONF_VERIFY_SSL: True}
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Jellyfin Basement"


async def test_cannot_connect(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    """Unreachable server."""
    aioclient_mock.get(f"{JELLYFIN_URL}/System/Info", exc=TimeoutError)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "jellyfin"})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_URL: JELLYFIN_URL, CONF_TOKEN: "x", CONF_VERIFY_SSL: True}
    )
    assert result["errors"] == {"base": "cannot_connect"}


async def test_already_configured(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, plex_entry: MockConfigEntry
) -> None:
    """The same server can't be added twice."""
    plex_entry.add_to_hass(hass)
    aioclient_mock.get(f"{PLEX_URL}/", json=PLEX_ROOT)
    aioclient_mock.get(f"{PLEX_URL}/status/sessions", json={"MediaContainer": {"size": 0}})
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "plex"})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_URL: PLEX_URL, CONF_TOKEN: "t", CONF_VERIFY_SSL: True}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_yaml_import(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    """Old YAML config is imported with a title that keeps the entity ID."""
    aioclient_mock.get("http://10.0.0.5:8096/System/Info", json=JF_INFO)
    with _no_setup():
        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": SOURCE_IMPORT},
            data={"server_type": "jellyfin", "host": "10.0.0.5", "name": "Media Streams", "ssl": False, "api_key": "k"},
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Media Streams Jellyfin"
    assert result["data"][CONF_URL] == "http://10.0.0.5:8096"
    assert result["data"][CONF_TOKEN] == "k"


async def test_yaml_platform_triggers_import(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """The legacy sensor platform imports and raises a repair issue."""
    from homeassistant.helpers import issue_registry as ir
    from homeassistant.setup import async_setup_component

    aioclient_mock.get("http://10.0.0.5:32400/", json=PLEX_ROOT)
    aioclient_mock.get("http://10.0.0.5:32400/status/sessions", json={"MediaContainer": {"size": 0}})
    assert await async_setup_component(
        hass,
        "sensor",
        {"sensor": [{"platform": DOMAIN, "server_type": "plex", "host": "10.0.0.5", "api_key": "t"}]},
    )
    await hass.async_block_till_done()
    entries = hass.config_entries.async_entries(DOMAIN)
    assert [e.title for e in entries] == ["Media Streams Plex"]
    assert ir.async_get(hass).async_get_issue(DOMAIN, "deprecated_yaml")
    assert hass.states.get("sensor.media_streams_plex").state == "0"


async def test_reauth(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, plex_entry: MockConfigEntry
) -> None:
    """A new token can be entered."""
    plex_entry.add_to_hass(hass)
    aioclient_mock.get(f"{PLEX_URL}/", json=PLEX_ROOT)
    aioclient_mock.get(f"{PLEX_URL}/status/sessions", json={"MediaContainer": {"size": 0}})
    result = await plex_entry.start_reauth_flow(hass)
    assert result["step_id"] == "reauth_confirm"
    with _no_setup():
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_TOKEN: "new-token", CONF_VERIFY_SSL: True}
        )
    assert result["reason"] == "reauth_successful"
    assert plex_entry.data[CONF_TOKEN] == "new-token"


async def test_options(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, plex_entry: MockConfigEntry
) -> None:
    """Polling and grace period can be changed."""
    plex_entry.add_to_hass(hass)
    aioclient_mock.get(f"{PLEX_URL}/status/sessions", json={"MediaContainer": {"size": 0}})
    await hass.config_entries.async_setup(plex_entry.entry_id)
    await hass.async_block_till_done()

    result = await hass.config_entries.options.async_init(plex_entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_SCAN_INTERVAL: 30, CONF_GRACE_PERIOD: 0}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert plex_entry.options == {CONF_SCAN_INTERVAL: 30, CONF_GRACE_PERIOD: 0}
    assert plex_entry.runtime_data.update_interval.total_seconds() == 30


async def test_token_header_injection_rejected(hass: HomeAssistant) -> None:
    """A token with a line break (header injection) or quote is refused, untrimmed tokens are cleaned."""
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "jellyfin"})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_URL: JELLYFIN_URL, CONF_TOKEN: 'abc"\r\nX-Evil: 1', CONF_VERIFY_SSL: True},
    )
    assert result["errors"] == {"base": "invalid_auth"}


async def test_token_is_trimmed(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    """Whitespace from copy-paste is removed before saving."""
    aioclient_mock.get(f"{JELLYFIN_URL}/System/Info", json=JF_INFO)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "jellyfin"})
    with _no_setup():
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_URL: JELLYFIN_URL, CONF_TOKEN: "  key \n", CONF_VERIFY_SSL: True}
        )
    assert result["data"][CONF_TOKEN] == "key"


async def test_reconfigure_keeps_token_and_never_sends_it(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, plex_entry: MockConfigEntry
) -> None:
    """The saved token isn't a form default (defaults reach the browser); blank keeps it."""
    plex_entry.add_to_hass(hass)
    aioclient_mock.get("http://nas:32400/", json=PLEX_ROOT)
    aioclient_mock.get("http://nas:32400/status/sessions", json={"MediaContainer": {"size": 0}})
    result = await plex_entry.start_reconfigure_flow(hass)
    token_field = next(k for k in result["data_schema"].schema if k == CONF_TOKEN)
    assert token_field.default is vol.UNDEFINED
    assert "plex-token" not in str(result["data_schema"].schema)
    with _no_setup():
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_URL: "nas", CONF_VERIFY_SSL: True}
        )
    assert result["reason"] == "reconfigure_successful"
    assert plex_entry.data[CONF_TOKEN] == "plex-token"
    assert plex_entry.data[CONF_URL] == "http://nas:32400"
