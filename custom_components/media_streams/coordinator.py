"""Polling and stabilisation of stream data."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
import hashlib
import logging
import secrets
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import MediaServerAuthError, MediaServerClient, MediaServerError, Session
from .const import (
    ART_URL,
    CONF_GRACE_PERIOD,
    CONF_SERVER_TYPE,
    DEFAULT_GRACE_PERIOD,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    EVENT_SESSION_ENDED,
    EVENT_SESSION_STARTED,
    FAILURE_TOLERANCE,
)

_LOGGER = logging.getLogger(__name__)

type MediaStreamsConfigEntry = ConfigEntry[MediaStreamsCoordinator]


@dataclass(slots=True)
class TrackedSession:
    """A session plus the bookkeeping that keeps the output stable."""

    session: Session
    started: datetime
    last_seen: datetime


@dataclass(slots=True)
class StreamsData:
    """What the entities read."""

    sessions: list[TrackedSession]
    updated: datetime

    @property
    def count(self) -> int:
        """Number of sessions."""
        return len(self.sessions)

    def count_state(self, state: str) -> int:
        """Number of sessions in a playback state."""
        return sum(1 for t in self.sessions if t.session.state == state)

    @property
    def transcoding(self) -> int:
        """Number of sessions being transcoded."""
        return sum(1 for t in self.sessions if t.session.method == "transcode")

    @property
    def bandwidth(self) -> int:
        """Total bitrate in kbit/s."""
        return sum(t.session.bitrate or 0 for t in self.sessions)


class MediaStreamsCoordinator(DataUpdateCoordinator[StreamsData]):
    """Poll a media server and smooth over the noise.

    * Sessions are ordered by when they were first seen, so lists don't reshuffle.
    * A session that disappears is kept for a grace period, so a client that
      drops out of one poll doesn't register as a stop and a restart.
    * A few failed polls in a row are tolerated before entities go unavailable.
    """

    config_entry: MediaStreamsConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: MediaStreamsConfigEntry, client: MediaServerClient
    ) -> None:
        """Initialise the coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} {entry.title}",
            update_interval=timedelta(
                seconds=entry.options.get("scan_interval", DEFAULT_SCAN_INTERVAL)
            ),
        )
        self.client = client
        self.server_type: str = entry.data[CONF_SERVER_TYPE]
        self.grace = timedelta(seconds=entry.options.get(CONF_GRACE_PERIOD, DEFAULT_GRACE_PERIOD))
        # Lets the frontend load artwork without exposing the server token.
        self.art_token = secrets.token_urlsafe(24)
        self._tracked: dict[str, TrackedSession] = {}
        self._failures = 0
        self._first_poll = True

    async def _async_update_data(self) -> StreamsData:
        try:
            sessions = await self.client.async_get_sessions()
        except MediaServerAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except MediaServerError as err:
            self._failures += 1
            if self.data is not None and self._failures < FAILURE_TOLERANCE:
                _LOGGER.debug(
                    "Poll %s/%s failed for %s, keeping last data: %s",
                    self._failures,
                    FAILURE_TOLERANCE,
                    self.config_entry.title,
                    err,
                )
                return self.data
            raise UpdateFailed(str(err)) from err

        self._failures = 0
        now = dt_util.utcnow()
        fire_events = not self._first_poll
        self._first_poll = False

        seen: set[str] = set()
        for session in sessions:
            if session.id in seen:  # Some clients report the same session twice.
                continue
            seen.add(session.id)
            tracked = self._tracked.get(session.id)
            if tracked is None:
                tracked = self._tracked[session.id] = TrackedSession(session, now, now)
                if fire_events:
                    self._fire(EVENT_SESSION_STARTED, tracked)
            else:
                tracked.session = session
                tracked.last_seen = now

        for session_id, tracked in list(self._tracked.items()):
            if session_id not in seen and now - tracked.last_seen > self.grace:
                del self._tracked[session_id]
                self._fire(EVENT_SESSION_ENDED, tracked)

        ordered = sorted(self._tracked.values(), key=lambda t: (t.started, t.session.id))
        return StreamsData(sessions=ordered, updated=now)

    def _fire(self, event: str, tracked: TrackedSession) -> None:
        self.hass.bus.async_fire(
            event,
            {
                "config_entry_id": self.config_entry.entry_id,
                "server": self.config_entry.title,
                "server_type": self.server_type,
                **self.session_attributes(tracked),
            },
        )

    def art_url(self, session: Session) -> str | None:
        """URL the frontend can load the session's artwork from."""
        if not session.image_path:
            return None
        url = ART_URL.format(entry_id=self.config_entry.entry_id, session_id=session.id)
        # The image path changes with the item, which busts the browser cache.
        version = hashlib.sha1(session.image_path.encode()).hexdigest()[:10]
        return f"{url}?token={self.art_token}&v={version}"

    def session_attributes(self, tracked: TrackedSession) -> dict[str, Any]:
        """Session as exposed in attributes and events."""
        return {
            **tracked.session.as_dict(),
            "started": tracked.started.isoformat(),
            # When `position` was observed; lets the card animate progress smoothly.
            "position_at": tracked.last_seen.isoformat(),
            "image": self.art_url(tracked.session),
        }

    def find_session(self, session_id: str) -> Session | None:
        """Look up a currently tracked session."""
        tracked = self._tracked.get(session_id)
        return tracked.session if tracked else None
