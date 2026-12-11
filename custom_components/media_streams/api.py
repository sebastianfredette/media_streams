"""Clients for the media servers, normalised to a common session model."""

from __future__ import annotations

import asyncio
from dataclasses import asdict, dataclass, field
import json
import logging
import math
from typing import Any
from urllib.parse import quote

import aiohttp
from yarl import URL

from .const import REQUEST_TIMEOUT, SERVER_TYPE_JELLYFIN, SERVER_TYPE_PLEX, VERSION
from .stream_info import clean_details, compact_media, jellyfin_details, location, plex_details, resolution

_LOGGER = logging.getLogger(__name__)

JELLYFIN_TICKS_PER_SECOND = 10_000_000

# Upper bounds on what we read from a server, so a broken or hostile server
# can't make Home Assistant buffer (or parse on the event loop) a huge response.
MAX_JSON_BYTES = 4 * 1024 * 1024
MAX_METADATA_BYTES = 1024 * 1024
MAX_IMAGE_BYTES = 8 * 1024 * 1024
OFFLOAD_JSON_BYTES = 256 * 1024  # parse larger bodies in a worker thread
MAX_REDIRECTS = 3
MAX_SOURCE_LOOKUPS = 3  # Plex library lookups per poll; the rest wait for the next poll
SOURCE_CACHE_SIZE = 64
# Bounds on what a server can put into Home Assistant's state machine. Session
# attributes are pushed to every open dashboard on every poll.
MAX_SESSIONS = 50
MAX_TEXT = 300
MAX_LIST = 20
# Raw server JSON is trimmed to these before any parsing logic runs, which caps
# the work every later step can do.
RAW_TEXT = 2048
RAW_LIST = 100
RAW_DEPTH = 12  # Plex: MediaContainer > Metadata > Media > Part > Stream > field

TEXT_FIELDS = ("id", "user", "title", "subtitle", "media_type", "state", "device",
               "client", "method", "quality", "location")
NUMBER_FIELDS = ("position", "duration", "bitrate")


def clean_token(token: str) -> str:
    """Strip a pasted token; reject characters that could break the HTTP header."""
    token = token.strip()
    if any(ord(c) < 0x20 or c in '"\\' for c in token):
        raise MediaServerAuthError("Token contains invalid characters")
    return token


async def _read_limited(resp: aiohttp.ClientResponse, limit: int) -> bytes:
    length = getattr(resp, "content_length", None)
    if length is not None and length > limit:
        raise MediaServerError(f"Response too large ({length} bytes)")
    body = bytearray()
    async for chunk in resp.content.iter_chunked(64 * 1024):
        body += chunk
        if len(body) > limit:
            raise MediaServerError(f"Response larger than {limit} bytes")
    return bytes(body)


def trim_raw(value: Any, depth: int = 0) -> Any:
    """Trim raw server JSON: long strings, long lists, wide dicts, deep nesting."""
    if isinstance(value, str):
        return value[:RAW_TEXT]
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if depth >= RAW_DEPTH:
        return None
    if isinstance(value, list):
        return [trim_raw(v, depth + 1) for v in value[:RAW_LIST]]
    if isinstance(value, dict):
        return {k: trim_raw(v, depth + 1) for k, v in list(value.items())[:RAW_LIST] if isinstance(k, str)}
    return None


def text(value: Any, limit: int = MAX_TEXT) -> str | None:
    """A display string, or None. Numbers become text; anything else is dropped."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        value = str(value)
    if not isinstance(value, str):
        return None
    # Lone surrogates are valid in json.loads but break HA's JSON encoder, which
    # would hide the whole sensor from every dashboard.
    value = value.encode("utf-8", "replace").decode("utf-8")
    return value if len(value) <= limit else value[: limit - 1] + "…"


def number(value: Any) -> int | float | None:
    """A finite number within what JavaScript holds exactly, or None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value if abs(value) < 2**53 else None


def _clean_session(session: Session) -> Session:
    """Force every field to its declared type and size."""
    for name in TEXT_FIELDS:
        setattr(session, name, text(getattr(session, name)))
    for name in NUMBER_FIELDS:
        setattr(session, name, number(getattr(session, name)))
    session.image_paths = [p for p in session.image_paths[:6] if isinstance(p, str) and len(p) <= 2048]
    session.details = clean_details(session.details)
    if not session.id:
        raise ValueError("session without an id")
    return session


def _parse_each(raws: list[Any], parse: Any, server: str) -> list[Session]:
    """Parse sessions one by one: one malformed entry must not break polling."""
    sessions = []
    for raw in raws[:MAX_SESSIONS]:
        try:
            sessions.append(_clean_session(parse(raw)))
        except Exception:  # noqa: BLE001 - server data can be anything
            _LOGGER.warning("Skipping a %s session that could not be read", server, exc_info=True)
    if len(raws) > MAX_SESSIONS:
        _LOGGER.warning("%s reported %s sessions; showing the first %s", server, len(raws), MAX_SESSIONS)
    return sessions


class MediaServerError(Exception):
    """The server could not be reached or returned something unusable."""


class MediaServerAuthError(MediaServerError):
    """The server rejected the token."""


@dataclass(slots=True)
class ServerInfo:
    """Identity of a media server."""

    server_id: str
    name: str
    version: str | None = None


@dataclass(slots=True)
class Session:
    """One playback session, in the same shape for every server type."""

    id: str
    user: str
    title: str
    subtitle: str | None = None
    media_type: str = "other"  # movie, episode, track, live, video, other
    state: str = "playing"  # playing, paused, buffering
    position: float | None = None  # seconds
    duration: float | None = None  # seconds
    device: str | None = None
    client: str | None = None
    method: str = "direct_play"  # direct_play, direct_stream, transcode
    quality: str | None = None
    bitrate: int | None = None  # kbit/s
    location: str | None = None  # lan, wan
    details: dict[str, Any] = field(default_factory=dict)  # see stream_info.py
    # Server-side paths of the artwork, best first; never exposed, they are proxied.
    image_paths: list[str] = field(default_factory=list, repr=False)

    @property
    def image_path(self) -> str | None:
        """Preferred artwork path."""
        return self.image_paths[0] if self.image_paths else None

    @property
    def progress(self) -> float | None:
        """Playback progress in percent."""
        if not self.duration or self.position is None:
            return None
        return round(min(100.0, max(0.0, self.position / self.duration * 100)), 1)

    def as_dict(self) -> dict[str, Any]:
        """Public representation, without server internals."""
        data = asdict(self)
        data.pop("image_paths")
        data["progress"] = self.progress
        return data


class MediaServerClient:
    """Base class for server clients."""

    server_type: str

    def __init__(
        self, session: aiohttp.ClientSession, url: str, token: str, *, verify_ssl: bool = True
    ) -> None:
        """Initialise the client."""
        self._http = session
        self.url = url.rstrip("/")
        self._token = clean_token(token)
        self._verify_ssl = verify_ssl

    def _headers(self) -> dict[str, str]:
        raise NotImplementedError

    async def _request(
        self,
        path: str,
        *,
        params: dict[str, str] | None = None,
        raw: bool = False,
        max_bytes: int = MAX_JSON_BYTES,
    ) -> Any:
        url = URL(f"{self.url}{path}")
        try:
            async with asyncio.timeout(REQUEST_TIMEOUT):
                for _ in range(MAX_REDIRECTS + 1):
                    # Redirects are followed by hand: aiohttp would forward our token
                    # headers to whatever host the server points at.
                    async with self._http.get(
                        url,
                        headers=self._headers(),
                        params=params,
                        ssl=None if self._verify_ssl else False,
                        allow_redirects=False,
                    ) as resp:
                        if resp.status in (301, 302, 303, 307, 308):
                            url = self._safe_redirect(url, resp.headers.get("Location"))
                            params = None  # already part of the redirect target
                            continue
                        if resp.status in (401, 403):
                            raise MediaServerAuthError(
                                f"Server rejected the token (HTTP {resp.status})"
                            )
                        if resp.status >= 400:
                            raise MediaServerError(f"HTTP {resp.status} from {path}")
                        if raw:
                            return (resp.content_type or ""), await _read_limited(
                                resp, MAX_IMAGE_BYTES
                            )
                        body = await _read_limited(resp, max_bytes)
                    try:
                        if len(body) > OFFLOAD_JSON_BYTES:
                            # Don't hold up the event loop parsing a big body.
                            data = await asyncio.get_running_loop().run_in_executor(
                                None, json.loads, body
                            )
                        else:
                            data = json.loads(body)
                    except (ValueError, RecursionError) as err:  # deep nesting -> RecursionError
                        raise MediaServerError(f"Invalid JSON from {path}") from err
                    return trim_raw(data)
                raise MediaServerError(f"Too many redirects from {path}")
        except TimeoutError as err:
            raise MediaServerError(f"Timed out talking to {self.url}") from err
        except aiohttp.ClientError as err:
            raise MediaServerError(f"Cannot connect to {self.url}: {err}") from err

    @staticmethod
    def _safe_redirect(current: URL, location: str | None) -> URL:
        """Allow a redirect only to the same host (and an http -> https upgrade)."""
        if not location:
            raise MediaServerError("Redirect without a target")
        try:
            target = current.join(URL(location))
            target.port  # noqa: B018 - validates the port
        except ValueError as err:
            raise MediaServerError("Malformed redirect target") from err
        same_host = target.host == current.host
        upgrade = current.scheme == "http" and target.scheme == "https"
        if not same_host or not (target.scheme == current.scheme or upgrade):
            raise MediaServerError(
                f"Server redirected to {target.origin()}; not following, so the token "
                "isn't sent there. Use that address instead."
            )
        return target

    async def async_get_server_info(self) -> ServerInfo:
        """Return the server identity. Also validates the token."""
        raise NotImplementedError

    async def async_get_sessions(self) -> list[Session]:
        """Return the sessions that are currently playing something."""
        raise NotImplementedError

    async def async_get_image(self, image_path: str) -> tuple[str, bytes]:
        """Fetch artwork. Returns content type and body."""
        return await self._request(image_path, raw=True)


class JellyfinClient(MediaServerClient):
    """Jellyfin (and Emby-compatible) server."""

    server_type = SERVER_TYPE_JELLYFIN

    def _headers(self) -> dict[str, str]:
        # Jellyfin 10.11 deprecated the X-MediaBrowser-Token / X-Emby-Token headers and
        # newer releases disable them by default; this form works on every version.
        return {
            "Authorization": (
                'MediaBrowser Client="Home Assistant Media Streams", '
                'Device="Home Assistant", DeviceId="ha-media-streams", '
                f'Version="{VERSION}", Token="{self._token}"'
            ),
            "Accept": "application/json",
        }

    async def async_get_server_info(self) -> ServerInfo:
        """Return the server identity."""
        data = await self._request("/System/Info")
        if not isinstance(data, dict) or "Id" not in data:
            raise MediaServerError("This does not look like a Jellyfin server")
        return ServerInfo(
            server_id=data["Id"],
            name=data.get("ServerName") or "Jellyfin",
            version=data.get("Version"),
        )

    async def async_get_sessions(self) -> list[Session]:
        """Return the active sessions."""
        data = await self._request("/Sessions", params={"activeWithinSeconds": "300"})
        if not isinstance(data, list):
            raise MediaServerError("Unexpected response from /Sessions")
        return _parse_each(
            [raw for raw in data if isinstance(raw, dict) and raw.get("NowPlayingItem")],
            self._parse,
            "Jellyfin",
        )

    @staticmethod
    def _parse(raw: dict[str, Any]) -> Session:
        item: dict[str, Any] = raw["NowPlayingItem"]
        play: dict[str, Any] = raw.get("PlayState") or {}
        transcode: dict[str, Any] = raw.get("TranscodingInfo") or {}
        item_type = item.get("Type", "")

        title = item.get("Name") or "Unknown"
        subtitle = None
        # Artwork owners, best first. Image tags are not always included in the
        # session payload, so they only decide order, never whether we try.
        art_ids: list[str | None] = []
        if item_type == "Episode":
            media_type = "episode"
            season, episode = item.get("ParentIndexNumber"), item.get("IndexNumber")
            code = f"S{season:02d}E{episode:02d}" if season is not None and episode is not None else None
            subtitle = " · ".join(p for p in (item.get("SeriesName"), code) if p) or None
            art_ids = [item.get("SeriesId"), item.get("SeasonId")]
        elif item_type == "Audio":
            media_type = "track"
            artist = item.get("AlbumArtist") or ", ".join(item.get("Artists") or [])
            subtitle = " · ".join(p for p in (artist, item.get("Album")) if p) or None
            art_ids = [item.get("AlbumId")]
        elif item_type == "Movie":
            media_type = "movie"
            subtitle = str(item["ProductionYear"]) if item.get("ProductionYear") else None
        elif item_type in ("TvChannel", "LiveTvProgram"):
            media_type = "live"
        else:
            media_type = "video" if item.get("MediaType") == "Video" else "other"

        if (item.get("ImageTags") or {}).get("Primary") and media_type in ("movie", "video", "live", "other"):
            art_ids.insert(0, item.get("Id"))
        else:
            art_ids.append(item.get("Id"))
        owners = [art_id for art_id in art_ids if art_id]
        # Posters first, then a thumb or backdrop for items without one.
        image_paths = list(
            dict.fromkeys(
                [f"/Items/{quote(str(o), safe='')}/Images/Primary?maxHeight=360&quality=85" for o in owners]
                + [
                    f"/Items/{quote(str(owners[-1]), safe='')}/Images/{kind}?maxHeight=360&quality=85"
                    for kind in ("Thumb", "Backdrop")
                    if owners
                ]
            )
        )

        method = {
            "DirectPlay": "direct_play",
            "DirectStream": "direct_stream",
            "Transcode": "transcode",
        }.get(play.get("PlayMethod") or "", "direct_play")
        if method == "transcode" and transcode.get("IsVideoDirect") and transcode.get("IsAudioDirect"):
            method = "direct_stream"  # remux only

        width = transcode.get("Width") if method == "transcode" else None
        height = transcode.get("Height") if method == "transcode" else None
        if not height:
            video = next(
                (s for s in item.get("MediaStreams") or [] if s.get("Type") == "Video"), {}
            )
            width = video.get("Width") or item.get("Width")
            height = video.get("Height") or item.get("Height")

        bitrate = transcode.get("Bitrate")
        if not bitrate:
            bitrate = sum(
                s.get("BitRate") or 0
                for s in item.get("MediaStreams") or []
                if s.get("Type") in ("Video", "Audio") and s.get("IsDefault", True)
            ) or None

        ticks = item.get("RunTimeTicks")
        pos_ticks = play.get("PositionTicks")
        details = jellyfin_details(raw, method)
        return Session(
            id=text(raw.get("Id"), 128) or f"{text(raw.get('DeviceId'), 64)}-{text(item.get('Id'), 64)}",
            user=raw.get("UserName") or "Unknown",
            title=title,
            subtitle=subtitle,
            media_type=media_type,
            state="paused" if play.get("IsPaused") else "playing",
            position=pos_ticks / JELLYFIN_TICKS_PER_SECOND if pos_ticks is not None else None,
            duration=ticks / JELLYFIN_TICKS_PER_SECOND if ticks else None,
            device=raw.get("DeviceName"),
            client=raw.get("Client"),
            method=method,
            quality=resolution(height, width) if media_type != "track" else None,
            bitrate=round(bitrate / 1000) if bitrate else None,
            location=location(raw.get("RemoteEndPoint")),
            details=details,
            image_paths=image_paths,
        )


class PlexClient(MediaServerClient):
    """Plex Media Server."""

    server_type = SERVER_TYPE_PLEX

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        """Initialise the client."""
        super().__init__(*args, **kwargs)
        # (ratingKey, media id) -> original media, for transcode source details.
        self._source_cache: dict[tuple[str, str], dict[str, Any] | None] = {}

    def _headers(self) -> dict[str, str]:
        return {
            "X-Plex-Token": self._token,
            "X-Plex-Product": "Home Assistant Media Streams",
            "X-Plex-Version": VERSION,
            "X-Plex-Client-Identifier": "ha-media-streams",
            "Accept": "application/json",
        }

    async def async_get_server_info(self) -> ServerInfo:
        """Return the server identity."""
        data = await self._request("/")
        container = data.get("MediaContainer") if isinstance(data, dict) else None
        if not container or "machineIdentifier" not in container:
            raise MediaServerError("This does not look like a Plex server")
        # The root endpoint answers without a token on some setups, so check sessions too.
        await self._request("/status/sessions")
        return ServerInfo(
            server_id=container["machineIdentifier"],
            name=container.get("friendlyName") or "Plex",
            version=container.get("version"),
        )

    async def async_get_sessions(self) -> list[Session]:
        """Return the active sessions."""
        data = await self._request("/status/sessions")
        container = data.get("MediaContainer") if isinstance(data, dict) else None
        if not isinstance(container, dict):
            raise MediaServerError("Unexpected response from /status/sessions")
        metadata = container.get("Metadata")
        raws = [raw for raw in metadata if isinstance(raw, dict)] if isinstance(metadata, list) else []
        sources = {}
        lookups = 0
        for index, raw in enumerate(raws[:MAX_SESSIONS]):
            if raw.get("TranscodeSession"):
                cached, media = self._cached_source(raw)
                if not cached and lookups < MAX_SOURCE_LOOKUPS:
                    lookups += 1
                    media = await self._source_media(raw)
                sources[index] = media
        return _parse_each(
            list(enumerate(raws)),
            lambda pair: self._parse(pair[1], sources.get(pair[0])),
            "Plex",
        )

    @staticmethod
    def _source_key(raw: dict[str, Any]) -> tuple[str, str] | None:
        rating_key = text(raw.get("ratingKey"), 64)
        if not rating_key:
            return None
        media = raw.get("Media")
        first = media[0] if isinstance(media, list) and media and isinstance(media[0], dict) else {}
        return rating_key, text(first.get("id"), 64) or ""

    def _cached_source(self, raw: dict[str, Any]) -> tuple[bool, dict[str, Any] | None]:
        key = self._source_key(raw)
        if key is None:
            return True, None
        if key in self._source_cache:
            return True, self._source_cache[key]
        return False, None

    async def _source_media(self, raw: dict[str, Any]) -> dict[str, Any] | None:
        """The library item's original media, because a transcode's session shows the output.

        Only a compact summary is cached, never the server's raw response.
        """
        key = self._source_key(raw)
        if key is None:
            return None
        rating_key, media_id = key
        media = None
        try:
            data = await self._request(
                f"/library/metadata/{quote(rating_key, safe='')}", max_bytes=MAX_METADATA_BYTES
            )
            items = data["MediaContainer"]["Metadata"]
            media_list = [m for m in items[0].get("Media") or [] if isinstance(m, dict)]
            chosen = next((m for m in media_list if text(m.get("id"), 64) == media_id), None) or (
                media_list[0] if media_list else None
            )
            media = compact_media(chosen) if chosen else None
        except MediaServerError as err:
            _LOGGER.debug("No source details for %s: %s", rating_key, err)
        except (KeyError, IndexError, TypeError, AttributeError, ValueError):
            _LOGGER.debug("Unreadable source details for %s", rating_key)
        if len(self._source_cache) >= SOURCE_CACHE_SIZE:
            self._source_cache.pop(next(iter(self._source_cache)))
        self._source_cache[key] = media
        return media

    @staticmethod
    def _parse(raw: dict[str, Any], source_media: dict[str, Any] | None = None) -> Session:
        player: dict[str, Any] = raw.get("Player") or {}
        session: dict[str, Any] = raw.get("Session") or {}
        transcode: dict[str, Any] = raw.get("TranscodeSession") or {}
        media_list: list[dict[str, Any]] = raw.get("Media") or [{}]
        media = next((m for m in media_list if m.get("selected")), media_list[0])
        plex_type = raw.get("type", "")

        title = raw.get("title") or "Unknown"
        subtitle = None
        thumbs = [raw.get("thumb")]
        if plex_type == "episode":
            media_type = "episode"
            season, episode = raw.get("parentIndex"), raw.get("index")
            code = f"S{int(season):02d}E{int(episode):02d}" if season is not None and episode is not None else None
            subtitle = " · ".join(p for p in (raw.get("grandparentTitle"), code) if p) or None
            thumbs = [raw.get("grandparentThumb"), raw.get("parentThumb"), *thumbs]
        elif plex_type == "track":
            media_type = "track"
            artist = raw.get("originalTitle") or raw.get("grandparentTitle")
            subtitle = " · ".join(p for p in (artist, raw.get("parentTitle")) if p) or None
            thumbs = [raw.get("parentThumb"), raw.get("grandparentThumb"), *thumbs]
        elif plex_type == "movie":
            media_type = "movie"
            subtitle = str(raw["year"]) if raw.get("year") else None
        else:
            media_type = "video" if plex_type == "clip" else "other"
        if raw.get("live") in (1, "1", True):
            media_type = "live"

        video_decision = transcode.get("videoDecision")
        audio_decision = transcode.get("audioDecision")
        if not transcode:
            method = "direct_play"
        elif "transcode" in (video_decision, audio_decision):
            method = "transcode"
        else:
            method = "direct_stream"

        quality = None
        if media_type != "track":
            video_res = str(media.get("videoResolution") or "")
            if method == "transcode" and video_decision == "transcode" and transcode.get("height"):
                quality = resolution(transcode.get("height"), transcode.get("width"))
            elif video_res:
                quality = "4K" if video_res.lower() == "4k" else (
                    f"{video_res}p" if video_res.isdigit() else video_res.upper()
                )

        state = player.get("state") or "playing"
        if state not in ("playing", "paused", "buffering"):
            state = "playing"

        image_paths = list(
            dict.fromkeys(
                "/photo/:/transcode?width=360&height=360&minSize=1&upscale=1&url="
                + quote(thumb, safe="")
                for thumb in thumbs
                if thumb
            )
        )

        duration = raw.get("duration")
        offset = raw.get("viewOffset")
        bandwidth = session.get("bandwidth") or media.get("bitrate")
        return Session(
            id=text(session.get("id"), 128)
            or text(raw.get("sessionKey"), 128)
            or text(player.get("machineIdentifier"), 128),
            user=(raw.get("User") or {}).get("title") or "Unknown",
            title=title,
            subtitle=subtitle,
            media_type=media_type,
            state=state,
            position=offset / 1000 if offset is not None else None,
            duration=duration / 1000 if duration else None,
            device=player.get("title") or player.get("device"),
            client=player.get("product"),
            method=method,
            quality=quality,
            bitrate=int(bandwidth) if bandwidth else None,
            location=session.get("location") or ("lan" if player.get("local") else None),
            details=plex_details(raw, method, source_media),
            image_paths=image_paths,
        )


def create_client(
    server_type: str,
    session: aiohttp.ClientSession,
    url: str,
    token: str,
    *,
    verify_ssl: bool = True,
) -> MediaServerClient:
    """Return the right client for the server type."""
    cls = JellyfinClient if server_type == SERVER_TYPE_JELLYFIN else PlexClient
    return cls(session, url, token, verify_ssl=verify_ssl)
