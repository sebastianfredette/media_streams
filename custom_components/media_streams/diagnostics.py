"""Diagnostics for Media Streams."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_TOKEN, CONF_URL
from homeassistant.core import HomeAssistant

from .coordinator import MediaStreamsConfigEntry

TO_REDACT = {CONF_TOKEN, CONF_URL, "image", "user", "address"}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: MediaStreamsConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    coordinator = entry.runtime_data
    data = coordinator.data
    return {
        "entry": async_redact_data({"data": dict(entry.data), "options": dict(entry.options)}, TO_REDACT),
        "last_update_success": coordinator.last_update_success,
        "sessions": async_redact_data(
            [coordinator.session_attributes(t) for t in data.sessions] if data else [], TO_REDACT
        ),
    }
