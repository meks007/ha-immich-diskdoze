"""UI configuration for a single Immich DiskDoze image entity."""
from __future__ import annotations

import logging
from typing import Any
try:
    import probatio as vol  # Current Home Assistant
except ImportError:
    import voluptuous as vol  # Older Home Assistant versions
from homeassistant import config_entries
from homeassistant.const import CONF_API_KEY, CONF_HOST
from homeassistant.core import callback
from homeassistant.data_entry_flow import FlowResult
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers import selector

from .client import AuthenticationError, ImmichClient, ImmichError, normalize_host
from .const import (DOMAIN, FAVORITES, CONF_SOURCE, CONF_SOURCE_NAME, CONF_INTERVAL,
    CONF_SYNC_HOURS, CONF_ORDER, CONF_RENDER, CONF_SIZE, DEFAULT_INTERVAL,
    DEFAULT_SYNC_HOURS, DEFAULT_ORDER, DEFAULT_RENDER, DEFAULT_SIZE)

_LOGGER = logging.getLogger(__name__)
_secret = getattr(vol, "Secret", lambda value: value)


def _credentials_schema(host: str = '') -> vol.Schema:
    return vol.Schema({
        vol.Required(CONF_HOST, default=host): str,
        vol.Required(_secret(CONF_API_KEY)): selector.TextSelector(selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)),
    })


class ConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Set up one album or the favorites collection."""
    VERSION = 1

    def __init__(self):
        self._data: dict[str, Any] = {}
        self._sources: dict[str, str] = {}

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        errors = {}
        if user_input is not None:
            try:
                host = normalize_host(user_input[CONF_HOST])
                client = ImmichClient(async_get_clientsession(self.hass), host, user_input[CONF_API_KEY])
                albums = await client.albums()
            except ValueError:
                errors['base'] = 'invalid_url'
            except AuthenticationError:
                errors['base'] = 'invalid_auth'
            except ImmichError:
                errors['base'] = 'cannot_connect'
            else:
                self._data = {CONF_HOST: host, CONF_API_KEY: user_input[CONF_API_KEY]}
                self._sources = {FAVORITES: 'Favorites', **{a['id']: a['albumName'] for a in albums}}
                return await self.async_step_source()
        return self.async_show_form(step_id='user', data_schema=_credentials_schema((user_input or {}).get(CONF_HOST, '')), errors=errors)

    async def async_step_source(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        errors = {}
        if user_input is not None:
            source = user_input[CONF_SOURCE]
            # Validate the selected source and asset.read before creating the entry.
            client = ImmichClient(async_get_clientsession(self.hass), self._data[CONF_HOST], self._data[CONF_API_KEY])
            try:
                await client.assets(source, first_page_only=True)
            except AuthenticationError:
                errors['base'] = 'invalid_auth'
            except ImmichError:
                errors['base'] = 'cannot_connect'
            else:
                await self.async_set_unique_id(f"{self._data[CONF_HOST].lower()}|{source}")
                self._abort_if_unique_id_configured()
                return self.async_create_entry(title=f"Immich DiskDoze: {self._sources[source]}", data={**self._data, CONF_SOURCE: source, CONF_SOURCE_NAME: self._sources[source]})
        choices = [selector.SelectOptionDict(value=key, label=name) for key, name in self._sources.items()]
        return self.async_show_form(step_id='source', data_schema=vol.Schema({vol.Required(CONF_SOURCE): selector.SelectSelector(selector.SelectSelectorConfig(options=choices, mode=selector.SelectSelectorMode.DROPDOWN))}), errors=errors)

    async def async_step_reauth(self, entry_data: dict[str, Any]) -> FlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        errors = {}
        entry = self._get_reauth_entry()
        if user_input is not None:
            client = ImmichClient(async_get_clientsession(self.hass), entry.data[CONF_HOST], user_input[CONF_API_KEY])
            try:
                await client.albums()
                await client.assets(entry.data[CONF_SOURCE], first_page_only=True)
            except AuthenticationError:
                errors['base'] = 'invalid_auth'
            except ImmichError:
                errors['base'] = 'cannot_connect'
            else:
                return self.async_update_reload_and_abort(entry, data_updates={CONF_API_KEY: user_input[CONF_API_KEY]})
        schema = vol.Schema({vol.Required(_secret(CONF_API_KEY)): selector.TextSelector(selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD))})
        return self.async_show_form(step_id='reauth_confirm', data_schema=schema, errors=errors)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: config_entries.ConfigEntry) -> config_entries.OptionsFlow:
        return OptionsFlow()


class OptionsFlow(config_entries.OptionsFlow):
    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        if user_input is not None:
            return self.async_create_entry(title='', data=user_input)
        opts = self.config_entry.options
        schema = vol.Schema({
            vol.Required(CONF_INTERVAL, default=opts.get(CONF_INTERVAL, DEFAULT_INTERVAL)): vol.All(vol.Coerce(int), vol.Range(min=5, max=86400)),
            vol.Required(CONF_SYNC_HOURS, default=opts.get(CONF_SYNC_HOURS, DEFAULT_SYNC_HOURS)): vol.All(vol.Coerce(int), vol.Range(min=0, max=720)),
            vol.Required(CONF_ORDER, default=opts.get(CONF_ORDER, DEFAULT_ORDER)): vol.In({'random': 'Random', 'sequential': 'Sequential'}),
            vol.Required(CONF_RENDER, default=opts.get(CONF_RENDER, DEFAULT_RENDER)): vol.In({'combine': 'Combine portraits', 'crop': 'Crop single image', 'contain': 'Fit without cropping'}),
            vol.Required(CONF_SIZE, default=opts.get(CONF_SIZE, DEFAULT_SIZE)): vol.In({'preview': 'Preview', 'fullsize': 'Full size'}),
        })
        return self.async_show_form(step_id='init', data_schema=schema)
