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
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.typing import ConfigType

from .api import MediaServerAuthError, MediaServerError, create_client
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
    try:
        client = create_client(
            entry.data[CONF_SERVER_TYPE],
            async_get_clientsession(hass, verify_ssl=entry.data.get(CONF_VERIFY_SSL, True)),
            entry.data[CONF_URL],
            entry.data[CONF_TOKEN],
            verify_ssl=entry.data.get(CONF_VERIFY_SSL, True),
        )
    except MediaServerAuthError as err:
        raise ConfigEntryAuthFailed(str(err)) from err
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

    Only artwork the integration has handed out for a session can be fetched, and
    only with the per-entry token that is published in the sensor attributes.
    """

    url = ART_URL
    name = f"api:{DOMAIN}:art"
    requires_auth = False  # <img> tags can't send auth headers; the token covers it.

    def __init__(self, hass: HomeAssistant) -> None:
        """Initialise the view."""
        self.hass = hass

    async def get(self, request: web.Request, entry_id: str, key: str) -> web.Response:
        """Return the artwork."""
        entry = self.hass.config_entries.async_get_entry(entry_id)
        if entry is None or entry.domain != DOMAIN or entry.state is not ConfigEntryState.LOADED:
            return web.Response(status=404)
        coordinator: MediaStreamsCoordinator = entry.runtime_data
        token = request.query.get("token", "")
        # Same answer as an unknown entry, so the endpoint can't be used to find entry IDs.
        if not hmac.compare_digest(token.encode(), coordinator.art_token.encode()):
            return web.Response(status=404)
        paths = coordinator.art_paths(key)
        if not paths:
            return web.Response(status=404)
        cached = coordinator.art_cache.get(key)
        if cached:
            return _image_response(*cached)
        # At most a few upstream fetches per server at a time, so a flood of
        # requests can't tie up the connections polling needs.
        async with coordinator.art_fetch_limit:
            cached = coordinator.art_cache.get(key)
            if cached:
                return _image_response(*cached)
            result = await self._fetch(coordinator, paths)
        if result is None:
            return web.Response(status=404)
        coordinator.art_cache.put(key, *result)
        return _image_response(*result)

    @staticmethod
    async def _fetch(
        coordinator: MediaStreamsCoordinator, paths: list[str]
    ) -> tuple[str, bytes] | None:
        # Try each candidate (e.g. series poster, then the episode's own image).
        for path in paths:
            try:
                content_type, body = await coordinator.client.async_get_image(path)
            except MediaServerError as err:
                _log_art_failure(path, str(err))
                continue
            content_type = content_type.split(";")[0].strip().lower()
            # Raster formats only. SVG can carry script, and this response is served
            # from Home Assistant's own origin without login.
            if content_type not in SAFE_IMAGE_TYPES:
                _log_art_failure(path, f"server returned {content_type or 'no type'}, not a supported image")
                continue
            return content_type, body
        return None


def _image_response(content_type: str, body: bytes) -> web.Response:
    return web.Response(
        body=body,
        content_type=content_type,
        headers={
            "Cache-Control": "private, max-age=86400",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; sandbox",
        },
    )


SAFE_IMAGE_TYPES = frozenset(
    {"image/jpeg", "image/png", "image/webp", "image/gif", "image/avif"}
)

_logged_art_failures: set[str] = set()


def _log_art_failure(path: str, reason: str) -> None:
    """Log each failing artwork path once, so problems are visible without spamming."""
    if path in _logged_art_failures:
        _LOGGER.debug("Artwork fetch failed for %s: %s", path, reason)
        return
    if len(_logged_art_failures) < 200:
        _logged_art_failures.add(path)
    _LOGGER.warning("Could not fetch artwork %s: %s", path, reason)
