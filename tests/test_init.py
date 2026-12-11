"""Setup, sensors, stabilisation and the artwork proxy."""

from __future__ import annotations

import copy
from datetime import timedelta

from freezegun.api import FrozenDateTimeFactory

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component

from custom_components.media_streams.const import (
    CARD_URL,
    EVENT_SESSION_ENDED,
    EVENT_SESSION_STARTED,
)

from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_capture_events,
    async_fire_time_changed,
)
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from .conftest import JELLYFIN_URL, PLEX_URL, load

ENTITY = "sensor.plex_nas"


async def _poll(hass: HomeAssistant, freezer: FrozenDateTimeFactory, seconds: int = 15) -> None:
    freezer.tick(timedelta(seconds=seconds))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


def _plex(aioclient_mock: AiohttpClientMocker, metadata: list | None = None, **kwargs) -> None:
    aioclient_mock.clear_requests()
    if metadata is None and not kwargs:
        kwargs["json"] = load("plex_sessions.json")
    elif metadata is not None:
        kwargs["json"] = {"MediaContainer": {"size": len(metadata), "Metadata": metadata}}
    aioclient_mock.get(f"{PLEX_URL}/status/sessions", **kwargs)
    aioclient_mock.get(f"{PLEX_URL}/library/metadata/9", json=load("plex_metadata_9.json"))


async def test_setup_and_sensors(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, plex_entry: MockConfigEntry
) -> None:
    """Entities are created with the right values."""
    _plex(aioclient_mock)
    plex_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(plex_entry.entry_id)
    await hass.async_block_till_done()
    assert plex_entry.state is ConfigEntryState.LOADED

    state = hass.states.get(ENTITY)
    assert state.state == "3"
    assert state.attributes["unit_of_measurement"] == "streams"
    assert state.attributes["playing"] == 1
    assert state.attributes["paused"] == 1
    sessions = state.attributes["sessions"]
    assert [s["id"] for s in sessions] == ["plex-a", "plex-b", "plex-c"]
    assert sessions[0]["image"].startswith(f"/api/media_streams/art/{plex_entry.entry_id}/")
    assert "?token=" in sessions[0]["image"]
    assert "image_path" not in sessions[0]

    assert hass.states.get("sensor.plex_nas_transcoding").state == "1"
    bandwidth = hass.states.get("sensor.plex_nas_bandwidth")
    assert float(bandwidth.state) == 25.32  # 21000 + 4000 + 320 kbit/s
    assert bandwidth.attributes["unit_of_measurement"] == "Mbit/s"

    assert await hass.config_entries.async_unload(plex_entry.entry_id)


async def test_legacy_entity_id_kept(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, jellyfin_entry: MockConfigEntry
) -> None:
    """An imported entry keeps the old sensor.media_streams_jellyfin entity ID."""
    aioclient_mock.get(f"{JELLYFIN_URL}/Sessions", json=load("jellyfin_sessions.json"))
    jellyfin_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(jellyfin_entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.media_streams_jellyfin").state == "3"


async def test_order_is_stable(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    plex_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The server shuffling its list does not reorder ours; new sessions go last."""
    metadata = load("plex_sessions.json")["MediaContainer"]["Metadata"]
    _plex(aioclient_mock, metadata)
    plex_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(plex_entry.entry_id)
    await hass.async_block_till_done()

    newcomer = copy.deepcopy(metadata[0])
    newcomer["Session"]["id"] = "plex-new"
    _plex(aioclient_mock, [newcomer, metadata[2], metadata[0], metadata[1]])
    await _poll(hass, freezer)

    ids = [s["id"] for s in hass.states.get(ENTITY).attributes["sessions"]]
    assert ids == ["plex-a", "plex-b", "plex-c", "plex-new"]


async def test_grace_period_and_events(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    plex_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """A session that drops out briefly is kept; one that is gone for good ends."""
    started = async_capture_events(hass, EVENT_SESSION_STARTED)
    ended = async_capture_events(hass, EVENT_SESSION_ENDED)
    metadata = load("plex_sessions.json")["MediaContainer"]["Metadata"]
    _plex(aioclient_mock, metadata)
    plex_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(plex_entry.entry_id)
    await hass.async_block_till_done()
    assert started == []  # No events for sessions already running at startup.

    # plex-b misses one poll: still counted, no events.
    _plex(aioclient_mock, [metadata[0], metadata[2]])
    await _poll(hass, freezer)
    assert hass.states.get(ENTITY).state == "3"
    _plex(aioclient_mock, metadata)
    await _poll(hass, freezer)
    assert hass.states.get(ENTITY).state == "3"
    assert ended == []

    # plex-b really stops: gone once the 45 s grace period has passed.
    _plex(aioclient_mock, [metadata[0], metadata[2]])
    await _poll(hass, freezer)
    await _poll(hass, freezer)
    await _poll(hass, freezer)
    assert hass.states.get(ENTITY).state == "3"
    await _poll(hass, freezer)
    assert hass.states.get(ENTITY).state == "2"
    assert len(ended) == 1
    assert ended[0].data["id"] == "plex-b"
    assert ended[0].data["user"] == "sam"

    # A brand new session fires a started event.
    _plex(aioclient_mock, metadata)
    await _poll(hass, freezer)
    assert len(started) == 1
    assert started[0].data["title"] == "A Movie"
    assert started[0].data["server"] == "Plex NAS"


async def test_failures_tolerated(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    plex_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """A couple of failed polls keep the last value; persistent failure goes unavailable."""
    _plex(aioclient_mock)
    plex_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(plex_entry.entry_id)
    await hass.async_block_till_done()

    _plex(aioclient_mock, status=500)
    await _poll(hass, freezer)
    await _poll(hass, freezer)
    assert hass.states.get(ENTITY).state == "3"
    await _poll(hass, freezer)
    assert hass.states.get(ENTITY).state == STATE_UNAVAILABLE

    _plex(aioclient_mock)
    await _poll(hass, freezer)
    assert hass.states.get(ENTITY).state == "3"


async def test_auth_failure_starts_reauth(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    plex_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """A rejected token starts a reauth flow instead of failing silently."""
    _plex(aioclient_mock)
    plex_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(plex_entry.entry_id)
    await hass.async_block_till_done()

    _plex(aioclient_mock, status=401)
    await _poll(hass, freezer)
    flows = hass.config_entries.flow.async_progress()
    assert [f["context"]["source"] for f in flows] == ["reauth"]


async def test_artwork_proxy_and_card(
    hass: HomeAssistant,
    hass_client_no_auth,
    aioclient_mock: AiohttpClientMocker,
    plex_entry: MockConfigEntry,
) -> None:
    """Artwork needs the token and only serves active sessions; the card is served."""
    await async_setup_component(hass, "http", {})
    _plex(aioclient_mock)
    aioclient_mock.get(
        f"{PLEX_URL}/photo/:/transcode", content=b"\x89PNG", headers={"Content-Type": "image/png"}
    )
    plex_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(plex_entry.entry_id)
    await hass.async_block_till_done()

    client = await hass_client_no_auth()
    url = hass.states.get(ENTITY).attributes["sessions"][0]["image"]

    resp = await client.get(url)
    assert resp.status == 200
    assert await resp.read() == b"\x89PNG"
    assert resp.headers["Content-Type"] == "image/png"

    assert resp.headers["X-Content-Type-Options"] == "nosniff"
    assert "sandbox" in resp.headers["Content-Security-Policy"]

    resp = await client.get(url.replace("token=", "token=x"))
    assert resp.status == 404  # same as an unknown entry: nothing to enumerate
    resp = await client.get(url.split("?")[0] + "?token=%C3%A9")  # non-ASCII must not 500
    assert resp.status == 404
    key = url.split("/")[-1].split("?")[0]
    resp = await client.get(url.replace(f"/{key}?", "/nope?"))
    assert resp.status == 404

    resp = await client.get(CARD_URL)
    assert resp.status == 200
    assert "media-streams-card" in await resp.text()


async def test_artwork_falls_back(
    hass: HomeAssistant,
    hass_client_no_auth,
    aioclient_mock: AiohttpClientMocker,
    jellyfin_entry: MockConfigEntry,
) -> None:
    """If the series poster is missing, the episode's own image is used."""
    await async_setup_component(hass, "http", {})
    aioclient_mock.get(f"{JELLYFIN_URL}/Sessions", json=load("jellyfin_sessions.json"))
    aioclient_mock.get(f"{JELLYFIN_URL}/Items/series1/Images/Primary", status=404)
    aioclient_mock.get(
        f"{JELLYFIN_URL}/Items/ep1/Images/Primary", content=b"JPEG", headers={"Content-Type": "image/jpeg"}
    )
    jellyfin_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(jellyfin_entry.entry_id)
    await hass.async_block_till_done()

    client = await hass_client_no_auth()
    url = hass.states.get("sensor.media_streams_jellyfin").attributes["sessions"][0]["image"]
    resp = await client.get(url)
    assert resp.status == 200
    assert await resp.read() == b"JPEG"


async def test_artwork_survives_item_switch(
    hass: HomeAssistant,
    hass_client_no_auth,
    aioclient_mock: AiohttpClientMocker,
    plex_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """A URL handed out for one item keeps serving that item after the session moves on.

    Jellyfin merges playback from two tabs of one browser into one session that
    flips between items, so this happens in practice.
    """
    await async_setup_component(hass, "http", {})
    metadata = load("plex_sessions.json")["MediaContainer"]["Metadata"]
    _plex(aioclient_mock, [metadata[0]])
    plex_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(plex_entry.entry_id)
    await hass.async_block_till_done()
    show_url = hass.states.get(ENTITY).attributes["sessions"][0]["image"]

    switched = copy.deepcopy(metadata[1])
    switched["Session"]["id"] = "plex-a"  # same session, now playing the movie
    _plex(aioclient_mock, [switched])
    aioclient_mock.get(
        f"{PLEX_URL}/photo/:/transcode", content=b"POSTER", headers={"Content-Type": "image/jpeg"}
    )
    await _poll(hass, freezer)
    movie_url = hass.states.get(ENTITY).attributes["sessions"][0]["image"]
    assert movie_url != show_url

    client = await hass_client_no_auth()
    for url, thumb in ((show_url, "/library/metadata/3/"), (movie_url, "/library/metadata/9/")):
        aioclient_mock.mock_calls.clear()
        resp = await client.get(url)
        assert resp.status == 200
        assert aioclient_mock.mock_calls[0][1].query["url"].startswith(thumb)


async def test_artwork_rejects_unsafe_types(
    hass: HomeAssistant,
    hass_client_no_auth,
    aioclient_mock: AiohttpClientMocker,
    plex_entry: MockConfigEntry,
) -> None:
    """A server can't get SVG (scriptable) or HTML served from Home Assistant's origin."""
    await async_setup_component(hass, "http", {})
    _plex(aioclient_mock)
    aioclient_mock.get(
        f"{PLEX_URL}/photo/:/transcode",
        text="<svg xmlns='http://www.w3.org/2000/svg' onload='alert(1)'/>",
        headers={"Content-Type": "image/svg+xml"},
    )
    plex_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(plex_entry.entry_id)
    await hass.async_block_till_done()

    client = await hass_client_no_auth()
    url = hass.states.get(ENTITY).attributes["sessions"][0]["image"]
    resp = await client.get(url)
    assert resp.status == 404
    assert "svg" not in (resp.headers.get("Content-Type") or "")


async def test_malformed_session_is_skipped(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, plex_entry: MockConfigEntry
) -> None:
    """One unreadable session doesn't take the others (or the sensor) down."""
    metadata = load("plex_sessions.json")["MediaContainer"]["Metadata"]
    broken = copy.deepcopy(metadata[0])
    broken["Session"]["id"] = "broken"
    broken["parentIndex"] = "not a number"
    _plex(aioclient_mock, [broken, metadata[2], "garbage"])
    plex_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(plex_entry.entry_id)
    await hass.async_block_till_done()
    state = hass.states.get(ENTITY)
    assert state.state == "1"
    assert [s["id"] for s in state.attributes["sessions"]] == ["plex-c"]


async def test_oversized_response_rejected(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, plex_entry: MockConfigEntry
) -> None:
    """A huge response is refused instead of being buffered."""
    from custom_components.media_streams import api

    _plex(aioclient_mock, text="[" + " " * (api.MAX_JSON_BYTES + 10) + "]")
    plex_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(plex_entry.entry_id)
    await hass.async_block_till_done()
    assert plex_entry.state is ConfigEntryState.SETUP_RETRY


async def test_steady_playback_does_not_rewrite_state(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    plex_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Position advancing as expected keeps attributes unchanged; a seek republishes."""
    item = load("plex_sessions.json")["MediaContainer"]["Metadata"][0]  # playing, 600 s in
    _plex(aioclient_mock, [item])
    plex_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(plex_entry.entry_id)
    await hass.async_block_till_done()
    first = hass.states.get(ENTITY)

    item = copy.deepcopy(item)
    item["viewOffset"] += 15_000  # exactly as predicted 15 s later
    _plex(aioclient_mock, [item])
    await _poll(hass, freezer)
    assert hass.states.get(ENTITY).last_updated == first.last_updated

    item = copy.deepcopy(item)
    item["viewOffset"] += 600_000  # seek ahead 10 minutes
    _plex(aioclient_mock, [item])
    await _poll(hass, freezer)
    seeked = hass.states.get(ENTITY)
    assert seeked.last_updated != first.last_updated
    assert seeked.attributes["sessions"][0]["position"] == 1215


async def test_rotating_ids_are_capped(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    plex_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """A server inventing new session ids every poll can't grow the list past the cap."""
    from custom_components.media_streams.api import MAX_SESSIONS

    base = load("plex_sessions.json")["MediaContainer"]["Metadata"][2]
    plex_entry.add_to_hass(hass)
    for poll in range(4):
        batch = [{**base, "Session": {"id": f"p{poll}-{i}"}} for i in range(MAX_SESSIONS)]
        _plex(aioclient_mock, batch)
        if poll == 0:
            await hass.config_entries.async_setup(plex_entry.entry_id)
            await hass.async_block_till_done()
        else:
            await _poll(hass, freezer)
    assert int(hass.states.get(ENTITY).state) == MAX_SESSIONS


async def test_events_are_slim(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    plex_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Recorded events carry neither the artwork URL (token) nor the bulky details."""
    started = async_capture_events(hass, EVENT_SESSION_STARTED)
    _plex(aioclient_mock, [])
    plex_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(plex_entry.entry_id)
    await hass.async_block_till_done()
    _plex(aioclient_mock)
    await _poll(hass, freezer)
    assert started
    assert "image" not in started[0].data
    assert "details" not in started[0].data
