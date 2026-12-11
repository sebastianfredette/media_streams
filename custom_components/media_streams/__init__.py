"""The Media Streams integration."""

from __future__ import annotations

import hmac
import logging
from pathlib import Path

from aiohttp import web

from homeassistant.components.frontend import add_extra_js_url
from homeassistant.components.http import HomeAssistantView, StaticPathConfig
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_TOKEN, CONF_URL, CONF_VERIFY_SSL, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.typing import ConfigType

from .api import MediaServerError, create_client
from .const import ART_URL, CARD_FILENAME, CARD_URL, CONF_SERVER_TYPE, DOMAIN, VERSION
from .coordinator import MediaStreamsConfigEntry, MediaStreamsCoordinator

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [Platform.SENSOR]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Serve the dashboard card and the artwork proxy."""
    await hass.http.async_register_static_paths(
        [
            StaticPathConfig(
                CARD_URL, str(Path(__file__).parent / "frontend" / CARD_FILENAME), True
            )
        ]
    )
    # Loaded on every dashboard, so the card needs no manual resource entry.
    # The version query busts browser caches after an update.
    if "frontend" in hass.config.components:
        add_extra_js_url(hass, f"{CARD_URL}?v={VERSION}")
    hass.http.register_view(ArtworkView(hass))
    return True


async def async_setup_entry(hass: HomeAssistant, entry: MediaStreamsConfigEntry) -> bool:
    """Set up a media server from a config entry."""
    client = create_client(
        entry.data[CONF_SERVER_TYPE],
        async_get_clientsession(hass, verify_ssl=entry.data.get(CONF_VERIFY_SSL, True)),
        entry.data[CONF_URL],
        entry.data[CONF_TOKEN],
        verify_ssl=entry.data.get(CONF_VERIFY_SSL, True),
    )
    coordinator = MediaStreamsCoordinator(hass, entry, client)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_options_updated))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: MediaStreamsConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def _async_options_updated(hass: HomeAssistant, entry: MediaStreamsConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


class ArtworkView(HomeAssistantView):
    """Proxy artwork for active sessions, so the server token never reaches the browser.

    Only artwork of sessions that are playing right now can be fetched, and only
    with the per-entry token that is published in the sensor attributes.
    """

    url = ART_URL
    name = f"api:{DOMAIN}:art"
    requires_auth = False  # <img> tags can't send auth headers; the token covers it.

    def __init__(self, hass: HomeAssistant) -> None:
        """Initialise the view."""
        self.hass = hass

    async def get(self, request: web.Request, entry_id: str, session_id: str) -> web.Response:
        """Return the artwork."""
        entry = self.hass.config_entries.async_get_entry(entry_id)
        if entry is None or entry.domain != DOMAIN or entry.state is not ConfigEntryState.LOADED:
            return web.Response(status=404)
        coordinator: MediaStreamsCoordinator = entry.runtime_data
        token = request.query.get("token", "")
        if not hmac.compare_digest(token, coordinator.art_token):
            return web.Response(status=403)
        session = coordinator.find_session(session_id)
        if session is None or not session.image_paths:
            return web.Response(status=404)
        # Try each candidate (e.g. series poster, then the episode's own image).
        for path in session.image_paths:
            try:
                content_type, body = await coordinator.client.async_get_image(path)
            except MediaServerError as err:
                _log_art_failure(path, str(err))
                continue
            if not content_type.startswith("image/"):
                _log_art_failure(path, f"server returned {content_type}, not an image")
                continue
            return web.Response(
                body=body,
                content_type=content_type,
                headers={"Cache-Control": "private, max-age=86400"},
            )
        return web.Response(status=404)


_logged_art_failures: set[str] = set()


def _log_art_failure(path: str, reason: str) -> None:
    """Log each failing artwork path once, so problems are visible without spamming."""
    if path in _logged_art_failures:
        _LOGGER.debug("Artwork fetch failed for %s: %s", path, reason)
        return
    if len(_logged_art_failures) < 200:
        _logged_art_failures.add(path)
    _LOGGER.warning("Could not fetch artwork %s: %s", path, reason)
