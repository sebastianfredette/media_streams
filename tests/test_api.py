"""Parsing of server responses."""

from __future__ import annotations

from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

import pytest

from custom_components.media_streams.api import (
    MAX_SESSIONS,
    MAX_TEXT,
    JellyfinClient,
    MediaServerError,
    PlexClient,
)

from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from .conftest import JELLYFIN_URL, PLEX_URL, load


async def test_jellyfin_sessions(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    """Jellyfin sessions are parsed, using the modern auth header."""
    aioclient_mock.get(f"{JELLYFIN_URL}/Sessions", json=load("jellyfin_sessions.json"))
    client = JellyfinClient(async_get_clientsession(hass), JELLYFIN_URL, "jf-key")
    sessions = await client.async_get_sessions()

    headers = aioclient_mock.mock_calls[0][3]
    assert headers["Authorization"].startswith("MediaBrowser ")
    assert 'Token="jf-key"' in headers["Authorization"]
    assert "X-MediaBrowser-Token" not in headers

    # The idle session is dropped; the one without a PlayMethod yet is kept.
    assert [s.id for s in sessions] == ["jf-session-episode", "jf-session-starting", "jf-session-music"]

    episode, movie, track = sessions
    assert episode.title == "Pilot"
    assert episode.subtitle == "The Show · S01E02"
    assert episode.media_type == "episode"
    assert episode.method == "transcode"
    assert episode.quality == "720p"  # transcoded output, not the source
    assert episode.bitrate == 8000
    assert episode.position == 600
    assert episode.duration == 2400
    assert episode.progress == 25.0
    assert episode.image_path.startswith("/Items/series1/Images/Primary")
    assert any(p.startswith("/Items/ep1/Images/Primary") for p in episode.image_paths)  # fallback

    assert movie.method == "direct_play"
    assert movie.quality == "4K"
    assert movie.subtitle == "2024"
    assert movie.image_path.startswith("/Items/mov1/Images/Primary")

    assert track.media_type == "track"
    assert track.state == "paused"
    assert track.subtitle == "Band · Record"
    assert track.quality is None
    assert track.image_path.startswith("/Items/alb1/Images/Primary")
    assert "image_path" not in track.as_dict()


async def test_plex_sessions(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    """Plex sessions are parsed from JSON."""
    aioclient_mock.get(f"{PLEX_URL}/status/sessions", json=load("plex_sessions.json"))
    aioclient_mock.get(f"{PLEX_URL}/library/metadata/9", json=load("plex_metadata_9.json"))
    client = PlexClient(async_get_clientsession(hass), PLEX_URL, "plex-token")
    sessions = await client.async_get_sessions()
    assert aioclient_mock.mock_calls[0][3]["X-Plex-Token"] == "plex-token"

    episode, movie, track = sessions
    assert episode.id == "plex-a"
    assert episode.subtitle == "The Show · S01E02"
    assert episode.method == "direct_play"
    assert episode.quality == "1080p"
    assert episode.bitrate == 21000
    assert "%2Flibrary%2Fmetadata%2F3%2Fthumb" in episode.image_path  # show poster

    assert movie.method == "transcode"
    assert movie.state == "buffering"
    assert movie.quality == "720p"
    assert movie.location == "wan"

    assert track.media_type == "track"
    assert track.state == "paused"
    assert track.subtitle == "Band · Record"
    assert track.quality is None


async def test_jellyfin_details(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    """Transcode reasons and source/output tracks for Jellyfin."""
    aioclient_mock.get(f"{JELLYFIN_URL}/Sessions", json=load("jellyfin_sessions.json"))
    client = JellyfinClient(async_get_clientsession(hass), JELLYFIN_URL, "jf-key")
    episode, movie, _track = await client.async_get_sessions()

    d = episode.details
    assert d["reasons"] == [
        "Video codec unsupported",
        "Subtitles burned in",
    ]
    assert d["video"] == {"decision": "transcode", "source": "HEVC 1080p HDR10", "output": "H.264 720p"}
    assert d["audio"] == {"decision": "copy", "source": "EAC3 5.1 · ENG", "output": None}
    assert d["subtitle"] == {"decision": "burn", "source": "English (PGS)", "output": None}
    assert d["container"] == {"source": "MKV", "output": "MPEG-TS"}
    assert d["hardware"] == "Intel Quick Sync"
    assert d["source_bitrate"] == 10640
    assert episode.location == "wan"

    assert movie.details["reasons"] == []
    assert movie.details["video"]["decision"] == "direct"
    assert movie.details["hardware"] is None
    assert movie.location == "lan"


async def test_plex_details(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    """Plex transcode details use the library item for the source and infer reasons."""
    aioclient_mock.get(f"{PLEX_URL}/status/sessions", json=load("plex_sessions.json"))
    aioclient_mock.get(f"{PLEX_URL}/library/metadata/9", json=load("plex_metadata_9.json"))
    client = PlexClient(async_get_clientsession(hass), PLEX_URL, "plex-token")
    episode, movie, _track = await client.async_get_sessions()

    d = movie.details
    assert d["video"] == {"decision": "transcode", "source": "HEVC 4K HDR10", "output": "H.264 720p"}
    assert d["audio"] == {"decision": "transcode", "source": "TrueHD 7.1 · ENG", "output": "AAC Stereo"}
    assert d["subtitle"]["decision"] == "burn"
    assert d["reasons"] == [
        "PGS subtitles burned in",
        "HEVC video unsupported",
        "TrueHD audio unsupported",
    ]
    assert d["container"] == {"source": "MKV", "output": "MPEG-TS"}
    assert d["source_bitrate"] == 60000
    assert d["hardware"] == "Intel (QuickSync)"
    assert d["speed"] == 1.5  # 1.4 rounded to the nearest 0.5x
    assert d["address"] == "198.51.100.9"

    assert episode.details["video"]["decision"] == "direct"
    assert episode.details["reasons"] == []
    assert episode.details["audio"]["source"] == "EAC3 5.1 · ENG"

    # The library lookup is cached: a second poll doesn't fetch it again.
    calls = len(aioclient_mock.mock_calls)
    await client.async_get_sessions()
    assert len(aioclient_mock.mock_calls) == calls + 1


async def test_redirect_same_host_followed(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    """http -> https on the same host is followed."""
    aioclient_mock.get(
        f"{JELLYFIN_URL}/Sessions", status=301, headers={"Location": "https://jf.local:8920/Sessions"}
    )
    aioclient_mock.get("https://jf.local:8920/Sessions", json=[])
    client = JellyfinClient(async_get_clientsession(hass), JELLYFIN_URL, "jf-key")
    assert await client.async_get_sessions() == []


async def test_redirect_other_host_refused(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    """A redirect elsewhere is not followed, so the token never goes there."""
    aioclient_mock.get(
        f"{PLEX_URL}/status/sessions", status=302, headers={"Location": "https://sso.example.com/login"}
    )
    client = PlexClient(async_get_clientsession(hass), PLEX_URL, "plex-token")
    with pytest.raises(MediaServerError, match="not following"):
        await client.async_get_sessions()
    assert all("sso.example.com" not in str(call[1]) for call in aioclient_mock.mock_calls)


async def test_server_data_is_bounded(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    """Huge text, absurd numbers and too many sessions are clamped."""
    base = load("plex_sessions.json")["MediaContainer"]["Metadata"][2]
    many = []
    for i in range(MAX_SESSIONS + 10):
        item = {**base, "Session": {"id": f"s{i}"}, "title": "x" * 10_000, "duration": 1e308 * 10}
        many.append(item)
    aioclient_mock.get(f"{PLEX_URL}/status/sessions", json={"MediaContainer": {"Metadata": many}})
    client = PlexClient(async_get_clientsession(hass), PLEX_URL, "plex-token")
    sessions = await client.async_get_sessions()
    assert len(sessions) == MAX_SESSIONS
    assert len(sessions[0].title) == MAX_TEXT
    assert sessions[0].duration is None  # infinity dropped


async def test_hostile_jellyfin_payload(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    """A huge reasons string, a dict id and a lone surrogate are all handled quickly."""
    import json
    import time

    import orjson

    base = load("jellyfin_sessions.json")[0]
    hostile = {
        **base,
        "Id": {"nested": "dict"},
        "NowPlayingItem": {**base["NowPlayingItem"], "Name": "bad \ud800 title"},
        "TranscodingInfo": {**base["TranscodingInfo"], "TranscodeReasons": "AbcDefGhi," * 300_000},
    }
    body = json.dumps([hostile])  # emits the lone surrogate as \\ud800, like a hostile server could
    aioclient_mock.get(f"{JELLYFIN_URL}/Sessions", text=body)
    client = JellyfinClient(async_get_clientsession(hass), JELLYFIN_URL, "jf-key")
    started = time.monotonic()
    (session,) = await client.async_get_sessions()
    assert time.monotonic() - started < 1
    assert len(session.details["reasons"]) <= 10
    assert isinstance(session.id, str)
    orjson.dumps(session.as_dict())  # what HA does; a lone surrogate would raise here


async def test_malformed_redirect(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    """A broken Location header is a server error, not a crash."""
    aioclient_mock.get(f"{PLEX_URL}/status/sessions", status=302, headers={"Location": "http://[::1"})
    client = PlexClient(async_get_clientsession(hass), PLEX_URL, "plex-token")
    with pytest.raises(MediaServerError):
        await client.async_get_sessions()
