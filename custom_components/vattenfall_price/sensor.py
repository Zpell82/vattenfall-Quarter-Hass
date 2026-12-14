"""Sensor platform for Vattenfall Price."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorEntityDescription
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import (
    ATTR_CURRENT_INTERVAL_START,
    ATTR_FORECAST_DATE,
    ATTR_FORECAST_HOURLY_PRICES,
    ATTR_FORECAST_INTERVAL_COUNT,
    ATTR_FORECAST_LAST_UPDATED,
    ATTR_FORECAST_NEXT_DATE,
    ATTR_FORECAST_POINTS,
    ATTR_FORECAST_RESOLUTION,
    ATTR_FORECAST_TODAY_POINTS,
    ATTR_FORECAST_TOMORROW_POINTS,
    ATTR_NEXT_INTERVAL_START,
    ATTR_NEXT_PRICE,
    ATTR_PREMISE_ID,
    ATTR_PRICE_COUNT,
    ATTR_UNIT,
    DOMAIN,
)
from .coordinator import VattenfallPriceDataUpdateCoordinator


@dataclass(frozen=True, kw_only=True)
class VattenfallPriceSensorEntityDescription(SensorEntityDescription):
    """Vattenfall sensor description."""

    value_fn: Callable[[dict[str, Any]], Any]


SENSOR_DESCRIPTIONS: tuple[VattenfallPriceSensorEntityDescription, ...] = (
    VattenfallPriceSensorEntityDescription(
        key="latest_quarter_hour_price",
        translation_key="latest_quarter_hour_price",
        name="Latest Quarter-Hour Price",
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement="SEK/kWh",
        value_fn=lambda data: data.get("latest_price"),
    ),
    VattenfallPriceSensorEntityDescription(
        key="next_quarter_hour_price",
        translation_key="next_quarter_hour_price",
        name="Next Quarter-Hour Price",
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement="SEK/kWh",
        value_fn=lambda data: data.get("next_price"),
    ),
    VattenfallPriceSensorEntityDescription(
        key="hourly_day_forecast",
        translation_key="hourly_day_forecast",
        name="Daily Quarter-Hour Prices",
        value_fn=lambda data: data.get("forecast_interval_count"),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Vattenfall price sensors from config entry."""
    runtime_data = hass.data[DOMAIN][entry.entry_id]
    coordinator: VattenfallPriceDataUpdateCoordinator = runtime_data["coordinator"]
    api = runtime_data["api"]

    entities = [
        VattenfallPriceSensor(coordinator, entry, api.premise_id, description)
        for description in SENSOR_DESCRIPTIONS
    ]
    async_add_entities(entities)


class VattenfallPriceSensor(CoordinatorEntity[VattenfallPriceDataUpdateCoordinator], SensorEntity):
    """Representation of a Vattenfall quarter-hour price sensor."""

    entity_description: VattenfallPriceSensorEntityDescription

    def __init__(
        self,
        coordinator: VattenfallPriceDataUpdateCoordinator,
        entry: ConfigEntry,
        premise_id: str,
        description: VattenfallPriceSensorEntityDescription,
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._entry = entry
        self._premise_id = premise_id
        self._attr_unique_id = f"{entry.entry_id}_{description.key}"

    @property
    def device_info(self) -> DeviceInfo:
        """Return metadata for the parent device."""
        return DeviceInfo(
            identifiers={(DOMAIN, self._entry.entry_id)},
            name=self._entry.title,
            manufacturer="Vattenfall",
            model="Selfservice API",
        )

    @property
    def native_value(self) -> Any:
        """Return current sensor value."""
        data = self.coordinator.data or {}
        return self.entity_description.value_fn(data)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return extra state attributes."""
        data = self.coordinator.data or {}
        attributes = {
            ATTR_PREMISE_ID: self._premise_id,
            ATTR_CURRENT_INTERVAL_START: data.get("latest_interval_start"),
            ATTR_NEXT_INTERVAL_START: data.get("next_interval_start"),
            ATTR_NEXT_PRICE: data.get("next_price"),
            ATTR_PRICE_COUNT: data.get("price_count"),
            ATTR_UNIT: data.get("unit"),
        }

        if self.entity_description.key == "hourly_day_forecast":
            today_points = self._compact_forecast_points(data.get("forecast_today_quarter_hour_prices"))
            tomorrow_points = self._compact_forecast_points(
                data.get("forecast_tomorrow_quarter_hour_prices")
            )
            attributes.update(
                {
                    ATTR_FORECAST_DATE: data.get("forecast_date"),
                    ATTR_FORECAST_NEXT_DATE: data.get("forecast_next_date"),
                    ATTR_FORECAST_INTERVAL_COUNT: data.get("forecast_interval_count"),
                    ATTR_FORECAST_HOURLY_PRICES: data.get("forecast_hourly_prices"),
                    ATTR_FORECAST_TODAY_POINTS: today_points,
                    ATTR_FORECAST_TOMORROW_POINTS: tomorrow_points,
                    ATTR_FORECAST_POINTS: [*today_points, *tomorrow_points],
                    ATTR_FORECAST_LAST_UPDATED: data.get("forecast_last_updated"),
                    ATTR_FORECAST_RESOLUTION: data.get("forecast_resolution"),
                }
            )

        return attributes

    @staticmethod
    def _compact_forecast_points(raw_points: Any) -> list[list[Any]]:
        """Return compact graph points as [iso_timestamp, price]."""
        if not isinstance(raw_points, list):
            return []

        compact: list[list[Any]] = []
        for point in raw_points:
            if not isinstance(point, dict):
                continue

            timestamp = point.get("interval_start")
            price = point.get("price")
            if not isinstance(timestamp, str) or not isinstance(price, int | float):
                continue

            compact.append([timestamp, round(float(price), 6)])

        return compact
