"""The Vattenfall Price integration."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .api import VattenfallPriceApiClient
from .const import (
    CONF_BASE_URL,
    CONF_CUSTOMER_ID,
    CONF_PASSWORD,
    CONF_PREMISE_ID,
    CONF_SCAN_INTERVAL,
    DEFAULT_BASE_URL,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
)
from .coordinator import VattenfallPriceDataUpdateCoordinator

PLATFORMS: list[Platform] = [Platform.SENSOR]


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Vattenfall Price from a config entry."""
    api = VattenfallPriceApiClient(
        hass=hass,
        base_url=entry.data.get(CONF_BASE_URL, DEFAULT_BASE_URL),
        customer_id=entry.data[CONF_CUSTOMER_ID],
        password=entry.data[CONF_PASSWORD],
        premise_id=entry.data[CONF_PREMISE_ID],
    )

    scan_interval: int = entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
    coordinator = VattenfallPriceDataUpdateCoordinator(
        hass=hass,
        api=api,
        update_interval_seconds=scan_interval,
    )
    await coordinator.async_config_entry_first_refresh()

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = {
        "api": api,
        "coordinator": coordinator,
    }

    entry.async_on_unload(entry.add_update_listener(async_reload_entry))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        runtime_data = hass.data[DOMAIN].pop(entry.entry_id)
        api: VattenfallPriceApiClient = runtime_data["api"]
        await api.async_close()
    return unload_ok


async def async_reload_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Reload config entry when options are updated."""
    await hass.config_entries.async_reload(entry.entry_id)
