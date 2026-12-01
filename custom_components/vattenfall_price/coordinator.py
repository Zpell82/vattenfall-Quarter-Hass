"""Data coordinator for Vattenfall Price integration."""

from __future__ import annotations

from datetime import timedelta
import logging
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import VattenfallPriceApiClient, VattenfallPriceInvalidAuthError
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

    async def _async_update_data(self) -> dict[str, Any]:
        """Fetch latest price snapshot from API."""
        try:
            return await self.api.async_get_latest_price_snapshot()
        except VattenfallPriceInvalidAuthError as err:
            raise ConfigEntryAuthFailed(f"Authentication failed: {err}") from err
        except Exception as err:
            raise UpdateFailed(f"Could not update quarter-hour prices: {err}") from err
