"""Polling and stabilisation of stream data."""

from __future__ import annotations

import asyncio
from collections import OrderedDict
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

from .api import MAX_SESSIONS, MediaServerAuthError, MediaServerClient, MediaServerError, Session
from .const import (
    ART_CACHE_SIZE,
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

# Drift (seconds) between predicted and reported position before republishing.
POSITION_TOLERANCE = 10

_LOGGER = logging.getLogger(__name__)

type MediaStreamsConfigEntry = ConfigEntry[MediaStreamsCoordinator]


class ArtCache:
    """Recently served artwork, bounded by total size, so repeat requests from
    several dashboards don't each go to the media server."""

    def __init__(self, max_bytes: int = 8 * 1024 * 1024, max_item: int = 1024 * 1024) -> None:
        """Initialise the cache."""
        self._items: OrderedDict[str, tuple[str, bytes]] = OrderedDict()
        self._size = 0
        self._max_bytes = max_bytes
        self._max_item = max_item

    def get(self, key: str) -> tuple[str, bytes] | None:
        """Return a cached image."""
        item = self._items.get(key)
        if item:
            self._items.move_to_end(key)
        return item

    def put(self, key: str, content_type: str, body: bytes) -> None:
        """Store an image if it is small enough."""
        if len(body) > self._max_item or key in self._items:
            return
        self._items[key] = (content_type, body)
        self._size += len(body)
        while self._size > self._max_bytes:
            _, (_, old) = self._items.popitem(last=False)
            self._size -= len(old)


@dataclass(slots=True)
class TrackedSession:
    """A session plus the bookkeeping that keeps the output stable."""

    session: Session
    started: datetime
    last_seen: datetime
    # When session.position was taken. Kept while playback runs as predicted, so
    # attributes don't change every poll (see _anchor_position).
    position_at: datetime | None = None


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
        # Artwork key -> server paths. URLs name the image, not the session, so a
        # session that switches item between render and fetch can't serve (and get
        # cached under) the wrong picture.
        self._art: OrderedDict[str, list[str]] = OrderedDict()
        self.art_cache = ArtCache()
        self.art_fetch_limit = asyncio.Semaphore(4)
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
                tracked = self._tracked[session.id] = TrackedSession(session, now, now, now)
                if fire_events:
                    self._fire(EVENT_SESSION_STARTED, tracked)
            else:
                self._anchor_position(tracked, session, now)
                tracked.session = session
                tracked.last_seen = now

        for session_id, tracked in list(self._tracked.items()):
            if session_id not in seen and now - tracked.last_seen > self.grace:
                del self._tracked[session_id]
                self._fire(EVENT_SESSION_ENDED, tracked)

        # Sessions held in their grace period don't count against the server's own
        # cap, so a server rotating session ids could grow this without bound.
        # Drop the longest-gone first.
        if len(self._tracked) > MAX_SESSIONS:
            held = sorted(
                (t for sid, t in self._tracked.items() if sid not in seen),
                key=lambda t: t.last_seen,
            )
            for tracked in held[: len(self._tracked) - MAX_SESSIONS]:
                del self._tracked[tracked.session.id]

        ordered = sorted(self._tracked.values(), key=lambda t: (t.started, t.session.id))
        return StreamsData(sessions=ordered, updated=now)

    @staticmethod
    def _anchor_position(tracked: TrackedSession, new: Session, now: datetime) -> None:
        """Keep the previous position while playback runs as predicted.

        Like media_player's media_position / media_position_updated_at: consumers
        compute the live position as position + (now - position_at). Republishing
        only on a seek, pause, resume or item change means a steadily playing
        stream causes no state writes, database rows or dashboard pushes.
        """
        old = tracked.session
        anchor = tracked.position_at
        same_item = (old.title, old.subtitle) == (new.title, new.subtitle)
        if anchor and same_item and old.position is not None and new.position is not None:
            if new.state == old.state == "paused" and abs(new.position - old.position) < 1:
                new.position = old.position
                return
            if new.state == old.state == "playing":
                expected = old.position + (now - anchor).total_seconds()
                if abs(new.position - expected) < POSITION_TOLERANCE:
                    new.position = old.position
                    return
        tracked.position_at = now

    def _fire(self, event: str, tracked: TrackedSession) -> None:
        # Events are stored in the database: keep them small, and leave out the
        # artwork URL (it carries the art token).
        data = tracked.session.as_dict()
        data.pop("details", None)
        self.hass.bus.async_fire(
            event,
            {
                "config_entry_id": self.config_entry.entry_id,
                "server": self.config_entry.title,
                "server_type": self.server_type,
                **data,
                "started": tracked.started.isoformat(),
            },
        )

    def art_url(self, session: Session) -> str | None:
        """URL the frontend can load the session's artwork from."""
        if not session.image_paths:
            return None
        key = hashlib.sha1("\n".join(session.image_paths).encode()).hexdigest()[:16]
        self._art[key] = list(session.image_paths)
        self._art.move_to_end(key)
        while len(self._art) > ART_CACHE_SIZE:
            self._art.popitem(last=False)
        url = ART_URL.format(entry_id=self.config_entry.entry_id, key=key)
        return f"{url}?token={self.art_token}"

    def session_attributes(self, tracked: TrackedSession) -> dict[str, Any]:
        """Session as exposed in attributes and events."""
        return {
            **tracked.session.as_dict(),
            "started": tracked.started.isoformat(),
            # When `position` was observed; lets the card animate progress smoothly.
            "position_at": (tracked.position_at or tracked.last_seen).isoformat(),
            "image": self.art_url(tracked.session),
        }

    def art_paths(self, key: str) -> list[str] | None:
        """Server paths for an artwork key handed out by art_url."""
        return self._art.get(key)
