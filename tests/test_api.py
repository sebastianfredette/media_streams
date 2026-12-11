"""Parsing of server responses."""

from __future__ import annotations

from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from custom_components.media_streams.api import JellyfinClient, PlexClient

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
