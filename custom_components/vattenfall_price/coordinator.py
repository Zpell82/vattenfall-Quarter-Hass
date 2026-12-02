"""Data coordinator for Vattenfall Price integration."""

from __future__ import annotations

from datetime import UTC, date, datetime
from datetime import timedelta
import logging
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import (
    VattenfallPriceApiClient,
    VattenfallPriceApiError,
    VattenfallPriceCannotConnectError,
    VattenfallPriceInvalidAuthError,
)
from .const import DOMAIN

LOGGER = logging.getLogger(__name__)


class VattenfallPriceDataUpdateCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Class to manage fetching Vattenfall quarter-hour prices."""

    def __init__(
        self,
        hass: HomeAssistant,
        api: VattenfallPriceApiClient,
        update_interval_seconds: int,
    ) -> None:
        super().__init__(
            hass,
            logger=LOGGER,
            name=DOMAIN,
            update_interval=timedelta(seconds=update_interval_seconds),
        )
        self.api = api
        self._last_successful_data: dict[str, Any] | None = None
        self._last_successful_at: datetime | None = None
        self._hourly_forecast_cache: dict[str, Any] | None = None
        self._hourly_forecast_last_refresh_date: date | None = None

    def _should_refresh_hourly_forecast(self, now_local: datetime) -> bool:
        """Return True when daily forecast should be refreshed."""
        if self._hourly_forecast_cache is None:
            return True
        if now_local.hour < 13:
            return False
        return self._hourly_forecast_last_refresh_date != now_local.date()

    async def _async_update_data(self) -> dict[str, Any]:
        """Fetch latest price snapshot from API."""
        now_local = datetime.now(tz=self.api.time_zone)

        try:
            data = await self.api.async_get_latest_price_snapshot()
            if self._should_refresh_hourly_forecast(now_local):
                forecast_day = now_local.date() + timedelta(days=1) if now_local.hour >= 13 else now_local.date()
                forecast = await self.api.async_get_hourly_day_forecast_snapshot(forecast_day)
                forecast["forecast_last_updated"] = datetime.now(tz=UTC).isoformat()
                self._hourly_forecast_cache = forecast
                self._hourly_forecast_last_refresh_date = now_local.date()

            if self._hourly_forecast_cache is not None:
                data = {**data, **self._hourly_forecast_cache}

            self._last_successful_data = data
            self._last_successful_at = datetime.now(tz=UTC)
            return data
        except VattenfallPriceInvalidAuthError as err:
            raise ConfigEntryAuthFailed(f"Authentication failed: {err}") from err
        except VattenfallPriceCannotConnectError as err:
            if self._last_successful_data is not None:
                LOGGER.warning(
                    "Temporary Vattenfall connectivity issue (%s). Using last known price snapshot from %s.",
                    err,
                    self._last_successful_at.isoformat() if self._last_successful_at else "unknown time",
                )
                return dict(self._last_successful_data)
            raise UpdateFailed(f"Could not connect to Vattenfall API: {err}") from err
        except VattenfallPriceApiError as err:
            if self._last_successful_data is not None:
                LOGGER.warning(
                    "Unexpected Vattenfall API payload/problem (%s). Using last known price snapshot from %s.",
                    err,
                    self._last_successful_at.isoformat() if self._last_successful_at else "unknown time",
                )
                return dict(self._last_successful_data)
            raise UpdateFailed(f"Could not parse Vattenfall API response: {err}") from err
        except Exception as err:
            raise UpdateFailed(f"Could not update quarter-hour prices: {err}") from err
