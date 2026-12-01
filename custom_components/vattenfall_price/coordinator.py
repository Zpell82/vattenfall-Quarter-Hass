"""Data coordinator for Vattenfall Price integration."""

from __future__ import annotations

from datetime import UTC, datetime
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

    async def _async_update_data(self) -> dict[str, Any]:
        """Fetch latest price snapshot from API."""
        try:
            data = await self.api.async_get_latest_price_snapshot()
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
