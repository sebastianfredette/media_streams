"""Constants for the Media Streams integration."""

from __future__ import annotations

from typing import Final

DOMAIN: Final = "media_streams"
VERSION: Final = "1.3.0"

CONF_SERVER_TYPE: Final = "server_type"
CONF_GRACE_PERIOD: Final = "grace_period"

SERVER_TYPE_JELLYFIN: Final = "jellyfin"
SERVER_TYPE_PLEX: Final = "plex"
SERVER_TYPES: Final = (SERVER_TYPE_JELLYFIN, SERVER_TYPE_PLEX)
SERVER_LABELS: Final = {SERVER_TYPE_JELLYFIN: "Jellyfin", SERVER_TYPE_PLEX: "Plex"}

DEFAULT_PORTS: Final = {SERVER_TYPE_JELLYFIN: 8096, SERVER_TYPE_PLEX: 32400}

DEFAULT_SCAN_INTERVAL: Final = 15  # seconds
MIN_SCAN_INTERVAL: Final = 5
DEFAULT_GRACE_PERIOD: Final = 45  # seconds a vanished session is kept before it counts as ended

# How many polls in a row may fail before the entities go unavailable.
# A single dropped request should not make the stream count blink to "unknown".
FAILURE_TOLERANCE: Final = 3

REQUEST_TIMEOUT: Final = 10

EVENT_SESSION_STARTED: Final = f"{DOMAIN}_session_started"
EVENT_SESSION_ENDED: Final = f"{DOMAIN}_session_ended"

CARD_FILENAME: Final = "media-streams-card.js"
CARD_URL: Final = f"/{DOMAIN}/{CARD_FILENAME}"
ART_URL: Final = f"/api/{DOMAIN}/art/{{entry_id}}/{{key}}"
ART_CACHE_SIZE: Final = 256
