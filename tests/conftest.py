"""Fixtures for Media Streams tests."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from homeassistant.const import CONF_TOKEN, CONF_URL, CONF_VERIFY_SSL

from custom_components.media_streams.const import CONF_SERVER_TYPE, DOMAIN

from pytest_homeassistant_custom_component.common import MockConfigEntry

FIXTURES = Path(__file__).parent / "fixtures"
PLEX_URL = "http://plex.local:32400"
JELLYFIN_URL = "http://jf.local:8096"


def load(name: str) -> Any:
    """Load a JSON fixture."""
    return json.loads((FIXTURES / name).read_text())


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Enable custom integrations."""


@pytest.fixture
def plex_entry() -> MockConfigEntry:
    """A Plex config entry."""
    return MockConfigEntry(
        domain=DOMAIN,
        title="Plex NAS",
        unique_id="plex-machine-id",
        data={
            CONF_SERVER_TYPE: "plex",
            CONF_URL: PLEX_URL,
            CONF_TOKEN: "plex-token",
            CONF_VERIFY_SSL: True,
        },
    )


@pytest.fixture
def jellyfin_entry() -> MockConfigEntry:
    """A Jellyfin config entry."""
    return MockConfigEntry(
        domain=DOMAIN,
        title="Media Streams Jellyfin",
        unique_id="jf-server-id",
        data={
            CONF_SERVER_TYPE: "jellyfin",
            CONF_URL: JELLYFIN_URL,
            CONF_TOKEN: "jf-key",
            CONF_VERIFY_SSL: True,
        },
    )
