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
from .const import DOMAIN, RESOLUTION_QUARTER_HOUR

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
        self._daily_prices_cache: dict[str, Any] | None = None
        self._daily_prices_last_refresh_date: date | None = None

    def _should_refresh_daily_prices(self, now_local: datetime) -> bool:
        """Return True when daily prices bundle should be refreshed."""
        if self._daily_prices_cache is None:
            return True
        if now_local.hour < 13:
            return False
        return self._daily_prices_last_refresh_date != now_local.date()

    async def _async_update_data(self) -> dict[str, Any]:
        """Fetch latest price snapshot from API."""
        now_local = datetime.now(tz=self.api.time_zone)

        try:
            data = await self.api.async_get_latest_price_snapshot()
            if self._should_refresh_daily_prices(now_local):
                today = now_local.date()
                tomorrow = today + timedelta(days=1)

                today_snapshot = await self.api.async_get_hourly_day_forecast_snapshot(today)
                today_qh = today_snapshot.get("forecast_quarter_hour_prices", [])
                today_hourly = today_snapshot.get("forecast_hourly_prices", [])

                tomorrow_snapshot: dict[str, Any] | None = None
                if now_local.hour >= 13:
                    try:
                        tomorrow_snapshot = await self.api.async_get_hourly_day_forecast_snapshot(tomorrow)
                    except VattenfallPriceApiError:
                        LOGGER.warning(
                            "Could not fetch next day quarter-hour prices yet; keeping only today's bundle."
                        )

                tomorrow_qh = (
                    tomorrow_snapshot.get("forecast_quarter_hour_prices", [])
                    if tomorrow_snapshot is not None
                    else []
                )
                tomorrow_hourly = (
                    tomorrow_snapshot.get("forecast_hourly_prices", [])
                    if tomorrow_snapshot is not None
                    else []
                )

                self._daily_prices_cache = {
                    "forecast_date": today.isoformat(),
                    "forecast_next_date": tomorrow.isoformat() if tomorrow_snapshot is not None else None,
                    "forecast_today_quarter_hour_prices": today_qh,
                    "forecast_tomorrow_quarter_hour_prices": tomorrow_qh,
                    "forecast_quarter_hour_prices": [*today_qh, *tomorrow_qh],
                    "forecast_hourly_prices": [*today_hourly, *tomorrow_hourly],
                    "forecast_interval_count": len(today_qh) + len(tomorrow_qh),
                    "forecast_hour_count": len(today_hourly) + len(tomorrow_hourly),
                    "forecast_resolution": RESOLUTION_QUARTER_HOUR,
                    "forecast_last_updated": datetime.now(tz=UTC).isoformat(),
                    "unit": today_snapshot.get("unit", data.get("unit", "SWEDISH_KRONA")),
                }
                self._daily_prices_last_refresh_date = now_local.date()

            if self._daily_prices_cache is not None:
                data = {**data, **self._daily_prices_cache}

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
