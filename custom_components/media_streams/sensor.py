"""Sensors for Media Streams."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import logging
from typing import Any

import voluptuous as vol

from homeassistant.components.sensor import (
    PLATFORM_SCHEMA as SENSOR_PLATFORM_SCHEMA,
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import SOURCE_IMPORT
from homeassistant.const import (
    CONF_API_KEY,
    CONF_HOST,
    CONF_NAME,
    CONF_PASSWORD,
    CONF_PORT,
    CONF_SSL,
    CONF_USERNAME,
    UnitOfDataRate,
)
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import config_validation as cv, issue_registry as ir
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.typing import ConfigType, DiscoveryInfoType
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import CONF_SERVER_TYPE, DOMAIN, SERVER_LABELS, SERVER_TYPES
from .coordinator import MediaStreamsConfigEntry, MediaStreamsCoordinator, StreamsData

_LOGGER = logging.getLogger(__name__)

PARALLEL_UPDATES = 0

# Legacy YAML schema, only kept so old configurations can be imported.
PLATFORM_SCHEMA = SENSOR_PLATFORM_SCHEMA.extend(
    {
        vol.Required(CONF_SERVER_TYPE): vol.In(SERVER_TYPES),
        vol.Required(CONF_HOST): cv.string,
        vol.Optional(CONF_PORT): cv.port,
        vol.Optional(CONF_NAME, default="Media Streams"): cv.string,
        vol.Optional(CONF_SSL, default=False): cv.boolean,
        vol.Optional(CONF_API_KEY): cv.string,
        vol.Optional(CONF_USERNAME): cv.string,
        vol.Optional(CONF_PASSWORD): cv.string,
    }
)


async def async_setup_platform(
    hass: HomeAssistant,
    config: ConfigType,
    async_add_entities: AddEntitiesCallback,
    discovery_info: DiscoveryInfoType | None = None,
) -> None:
    """Import YAML configuration into a config entry."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_IMPORT}, data=dict(config)
    )
    if (
        result["type"] is FlowResultType.CREATE_ENTRY
        or result.get("reason") == "already_configured"
    ):
        ir.async_create_issue(
            hass,
            DOMAIN,
            "deprecated_yaml",
            breaks_in_ha_version=None,
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key="deprecated_yaml",
        )
        return
    ir.async_create_issue(
        hass,
        DOMAIN,
        f"yaml_import_failed_{config[CONF_HOST]}",
        is_fixable=False,
        severity=ir.IssueSeverity.ERROR,
        translation_key="yaml_import_failed",
        translation_placeholders={
            "host": config[CONF_HOST],
            "server": SERVER_LABELS[config[CONF_SERVER_TYPE]],
            "reason": result.get("reason", "unknown"),
        },
    )


@dataclass(frozen=True, kw_only=True)
class StreamsSensorDescription(SensorEntityDescription):
    """Describes a Media Streams sensor."""

    value_fn: Callable[[StreamsData], int | float]


SENSORS: tuple[StreamsSensorDescription, ...] = (
    StreamsSensorDescription(
        key="transcoding",
        translation_key="transcoding",
        native_unit_of_measurement="streams",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda data: data.transcoding,
    ),
    StreamsSensorDescription(
        key="bandwidth",
        translation_key="bandwidth",
        device_class=SensorDeviceClass.DATA_RATE,
        native_unit_of_measurement=UnitOfDataRate.KILOBITS_PER_SECOND,
        suggested_unit_of_measurement=UnitOfDataRate.MEGABITS_PER_SECOND,
        suggested_display_precision=1,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda data: data.bandwidth,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MediaStreamsConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up sensors for a server."""
    coordinator = entry.runtime_data
    async_add_entities(
        [StreamsSensor(coordinator)]
        + [StreamsStatSensor(coordinator, description) for description in SENSORS]
    )


class MediaStreamsEntity(CoordinatorEntity[MediaStreamsCoordinator]):
    """Common base."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: MediaStreamsCoordinator, key: str) -> None:
        """Initialise the entity."""
        super().__init__(coordinator)
        entry = coordinator.config_entry
        self._attr_unique_id = f"{entry.unique_id or entry.entry_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.unique_id or entry.entry_id)},
            name=entry.title,
            manufacturer=SERVER_LABELS[coordinator.server_type],
            model="Media server",
            entry_type=DeviceEntryType.SERVICE,
            configuration_url=coordinator.client.url,
        )


class StreamsSensor(MediaStreamsEntity, SensorEntity):
    """Number of active streams, with the session list as an attribute."""

    # The entity takes the device name, e.g. "Media Streams Plex", which keeps
    # the entity ID from the old YAML integration (sensor.media_streams_plex).
    _attr_name = None
    _attr_translation_key = "streams"
    _attr_native_unit_of_measurement = "streams"
    _attr_state_class = SensorStateClass.MEASUREMENT
    # The session list changes every poll (playback position); keep it out of
    # the database. The count itself is still recorded for history graphs.
    _unrecorded_attributes = frozenset({"sessions"})

    def __init__(self, coordinator: MediaStreamsCoordinator) -> None:
        """Initialise the sensor."""
        super().__init__(coordinator, "streams")

    @property
    def native_value(self) -> int:
        """Return the number of streams."""
        return self.coordinator.data.count

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the sessions."""
        data = self.coordinator.data
        return {
            "server_type": self.coordinator.server_type,
            "playing": data.count_state("playing"),
            "paused": data.count_state("paused"),
            "sessions": [self.coordinator.session_attributes(t) for t in data.sessions],
        }


class StreamsStatSensor(MediaStreamsEntity, SensorEntity):
    """A number derived from the sessions."""

    entity_description: StreamsSensorDescription

    def __init__(
        self, coordinator: MediaStreamsCoordinator, description: StreamsSensorDescription
    ) -> None:
        """Initialise the sensor."""
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> int | float:
        """Return the value."""
        return self.entity_description.value_fn(self.coordinator.data)
