"""Immich DiskDoze integration."""
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_API_KEY, CONF_HOST, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .cache import remove_entry_cache
from .client import ImmichClient
from .const import DOMAIN

PLATFORMS = [Platform.IMAGE]


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up without waiting for Immich or cache preloading."""
    entry.runtime_data = ImmichClient(async_get_clientsession(hass), entry.data[CONF_HOST], entry.data[CONF_API_KEY])
    entry.async_on_unload(entry.add_update_listener(_reload_entry))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def _reload_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Delete both rendition caches when the integration is removed."""
    await hass.async_add_executor_job(
        remove_entry_cache, hass.config.path('.storage', DOMAIN, entry.entry_id)
    )
