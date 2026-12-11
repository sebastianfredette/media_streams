"""Clients for the media servers, normalised to a common session model."""

from __future__ import annotations

import asyncio
from dataclasses import asdict, dataclass, field
import logging
from typing import Any
from urllib.parse import quote

import aiohttp

from .const import REQUEST_TIMEOUT, SERVER_TYPE_JELLYFIN, SERVER_TYPE_PLEX, VERSION
from .stream_info import jellyfin_details, location, plex_details

_LOGGER = logging.getLogger(__name__)

JELLYFIN_TICKS_PER_SECOND = 10_000_000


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


def _resolution_label(width: int | None, height: int | None) -> str | None:
    if not height and not width:
        return None
    width = width or 0
    height = height or 0
    # Classify on width too, so letterboxed films (1920x800) still read as 1080p.
    if width >= 3800 or height >= 2100:
        return "4K"
    if width >= 1900 or height >= 1000:
        return "1080p"
    if width >= 1200 or height >= 700:
        return "720p"
    if height:
        return f"{height}p"
    return None


class MediaServerClient:
    """Base class for server clients."""

    server_type: str

    def __init__(
        self, session: aiohttp.ClientSession, url: str, token: str, *, verify_ssl: bool = True
    ) -> None:
        """Initialise the client."""
        self._http = session
        self.url = url.rstrip("/")
        self._token = token
        self._verify_ssl = verify_ssl

    def _headers(self) -> dict[str, str]:
        raise NotImplementedError

    async def _request(
        self, path: str, *, params: dict[str, str] | None = None, raw: bool = False
    ) -> Any:
        try:
            async with asyncio.timeout(REQUEST_TIMEOUT):
                resp = await self._http.get(
                    f"{self.url}{path}",
                    headers=self._headers(),
                    params=params,
                    ssl=None if self._verify_ssl else False,
                )
                if resp.status in (401, 403):
                    raise MediaServerAuthError(f"Server rejected the token (HTTP {resp.status})")
                if resp.status >= 400:
                    raise MediaServerError(f"HTTP {resp.status} from {path}")
                if raw:
                    return resp.content_type, await resp.read()
                try:
                    return await resp.json(content_type=None)
                except (ValueError, aiohttp.ContentTypeError) as err:
                    raise MediaServerError(f"Invalid JSON from {path}") from err
        except TimeoutError as err:
            raise MediaServerError(f"Timed out talking to {self.url}") from err
        except aiohttp.ClientError as err:
            raise MediaServerError(f"Cannot connect to {self.url}: {err}") from err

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
        return [self._parse(raw) for raw in data if raw.get("NowPlayingItem")]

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
                [f"/Items/{o}/Images/Primary?maxHeight=360&quality=85" for o in owners]
                + [
                    f"/Items/{owners[-1]}/Images/{kind}?maxHeight=360&quality=85"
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
            id=raw.get("Id") or f"{raw.get('DeviceId')}-{item.get('Id')}",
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
            quality=_resolution_label(width, height) if media_type != "track" else None,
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
        if container is None:
            raise MediaServerError("Unexpected response from /status/sessions")
        sessions = []
        for raw in container.get("Metadata") or []:
            source = await self._source_media(raw) if raw.get("TranscodeSession") else None
            sessions.append(self._parse(raw, source))
        return sessions

    async def _source_media(self, raw: dict[str, Any]) -> dict[str, Any] | None:
        """The library item's original media, because a transcode's session shows the output."""
        rating_key = raw.get("ratingKey")
        if not rating_key:
            return None
        media_id = str(next(iter(raw.get("Media") or []), {}).get("id", ""))
        key = (str(rating_key), media_id)
        if key in self._source_cache:
            return self._source_cache[key]
        media = None
        try:
            data = await self._request(f"/library/metadata/{rating_key}")
            items = (data.get("MediaContainer") or {}).get("Metadata") or [{}]
            media_list = items[0].get("Media") or []
            media = next((m for m in media_list if str(m.get("id")) == media_id), None) or (
                media_list[0] if media_list else None
            )
        except MediaServerError as err:
            _LOGGER.debug("No source details for %s: %s", rating_key, err)
        if len(self._source_cache) > 128:
            self._source_cache.clear()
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
            resolution = str(media.get("videoResolution") or "")
            if method == "transcode" and video_decision == "transcode" and transcode.get("height"):
                quality = _resolution_label(transcode.get("width"), transcode.get("height"))
            elif resolution:
                quality = "4K" if resolution.lower() == "4k" else (
                    f"{resolution}p" if resolution.isdigit() else resolution.upper()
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
            id=str(session.get("id") or raw.get("sessionKey") or player.get("machineIdentifier")),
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
