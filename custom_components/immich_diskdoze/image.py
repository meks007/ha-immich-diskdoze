"""One cached slideshow per config entry."""
from __future__ import annotations
import asyncio
from datetime import timedelta
import logging
import random

from homeassistant.components.image import ImageEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.util import dt as dt_util

from .cache import Cache
from .client import AuthenticationError, ImmichError
from .const import (DOMAIN, CONF_SOURCE, CONF_SOURCE_NAME, CONF_INTERVAL, CONF_SYNC_HOURS,
    CONF_ORDER, CONF_RENDER, CONF_SIZE, DEFAULT_INTERVAL, DEFAULT_SYNC_HOURS,
    DEFAULT_ORDER, DEFAULT_RENDER, DEFAULT_SIZE)
from .render import render_slide

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    async_add_entities([PreloadedImage(hass, entry)])


class PreloadedImage(ImageEntity):
    """Serve locally cached bytes; network activity is independent of rotation."""
    _attr_has_entity_name = True
    _attr_name = 'Slideshow'
    _attr_content_type = 'image/jpeg'
    _attr_should_poll = False

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry):
        super().__init__(hass)
        self.entry = entry
        self.client = entry.runtime_data
        self._attr_unique_id = f'{entry.entry_id}_slideshow'
        self.source = entry.data[CONF_SOURCE]
        self.source_name = entry.data[CONF_SOURCE_NAME]
        self.interval = entry.options.get(CONF_INTERVAL, DEFAULT_INTERVAL)
        self.sync_hours = entry.options.get(CONF_SYNC_HOURS, DEFAULT_SYNC_HOURS)
        self.order = entry.options.get(CONF_ORDER, DEFAULT_ORDER)
        self.render_mode = entry.options.get(CONF_RENDER, DEFAULT_RENDER)
        self.size = entry.options.get(CONF_SIZE, DEFAULT_SIZE)
        self.cache = Cache(hass.config.path('.storage', DOMAIN, entry.entry_id), self.size)
        self.assets: list[dict] = []
        self.versions: dict[str, str] = {}
        self.ready: set[str] = set()
        self.deck: list[str] = []
        self.current: bytes | None = None
        self.current_ids: list[str] = []
        self.status = 'starting'
        self.last_sync = None
        self._display_lock = asyncio.Lock()
        self._save_lock = asyncio.Lock()
        self._completed_since_save = 0

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(async_track_time_interval(self.hass, self._on_timer, timedelta(seconds=self.interval)))
        self.entry.async_create_background_task(self.hass, self._run(), f'{DOMAIN} cache {self.entry.entry_id}')

    @callback
    def _on_timer(self, now) -> None:
        self.entry.async_create_background_task(self.hass, self._advance(), f'{DOMAIN} rotate {self.entry.entry_id}')

    @property
    def extra_state_attributes(self):
        return {'source': self.source_name, 'cached_images': len(self.ready),
                'total_images': len(self.assets), 'sync_status': self.status,
                'last_sync': self.last_sync, 'asset_ids': self.current_ids}

    async def async_image(self) -> bytes | None:
        return self.current

    def _write_state(self) -> None:
        if self.hass and self.entity_id:
            self.async_write_ha_state()

    async def _run(self) -> None:
        try:
            self.assets, self.versions = await self.hass.async_add_executor_job(self.cache.load)
            self.ready = await self.hass.async_add_executor_job(self._find_ready, self.assets)
            if self.ready:
                await self._advance()
            while True:
                try:
                    success = await self._sync()
                except AuthenticationError:
                    self.status = 'authentication_error'
                    self._write_state()
                    self.entry.async_start_reauth(self.hass)
                    return
                except (ImmichError, OSError, ValueError) as err:
                    self.status = 'error'
                    self._write_state()
                    _LOGGER.warning('Immich sync failed; retaining cached images: %s', err)
                    success = False
                if not self.sync_hours:
                    return
                await asyncio.sleep(self.sync_hours * 3600 if success else min(self.sync_hours * 3600, 1800))
        except asyncio.CancelledError:
            raise
        except Exception:
            self.status = 'error'
            self._write_state()
            _LOGGER.exception('Unexpected cache task failure')

    def _find_ready(self, assets: list[dict]) -> set[str]:
        found = set()
        for item in assets:
            try:
                if self.cache.exists(item['id']):
                    found.add(item['id'])
            except OSError:
                continue
        return found

    async def _save(self) -> None:
        async with self._save_lock:
            await self.hass.async_add_executor_job(self.cache.save, list(self.assets), dict(self.versions))
            self._completed_since_save = 0

    async def _sync(self) -> bool:
        self.status = 'syncing'
        self._write_state()
        assets = await self.client.assets(self.source)
        ready = await self.hass.async_add_executor_job(self._find_ready, assets)
        self.assets, self.ready, self.deck = assets, ready, []
        valid = {item['id'] for item in assets}
        self.versions = {k: v for k, v in self.versions.items() if k in valid}
        await self._save()
        queue: asyncio.Queue = asyncio.Queue()
        for item in assets:
            if item['id'] not in ready or self.versions.get(item['id']) != item['revision']:
                queue.put_nowait(item)
        failed = 0
        auth_error: AuthenticationError | None = None

        async def worker():
            nonlocal failed, auth_error
            while not queue.empty() and auth_error is None:
                item = queue.get_nowait()
                try:
                    data = await self.client.image(item['id'], self.size)
                    await self.hass.async_add_executor_job(self.cache.write, item['id'], data)
                    self.versions[item['id']] = item['revision']
                    self.ready.add(item['id'])
                    self._completed_since_save += 1
                    if self._completed_since_save >= 25:
                        await self._save()
                        self._write_state()
                    if self.current is None:
                        await self._advance()
                except AuthenticationError as err:
                    auth_error = err
                except (ImmichError, OSError, ValueError) as err:
                    failed += 1
                    _LOGGER.warning('Could not cache asset %s: %s', item['id'], err)
                finally:
                    queue.task_done()

        tasks = [asyncio.create_task(worker()) for _ in range(min(3, queue.qsize()))]
        try:
            await asyncio.gather(*tasks)
        finally:
            for task in tasks:
                if not task.done():
                    task.cancel()
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)
        await self._save()
        if auth_error:
            raise auth_error
        self.status = 'partial' if failed else 'ready'
        if not failed:
            self.last_sync = dt_util.utcnow().isoformat()
        if self.ready and self.current is None:
            await self._advance()
        self._write_state()
        return not failed

    def _next(self) -> str | None:
        valid = [item['id'] for item in self.assets if item['id'] in self.ready]
        self.deck = [i for i in self.deck if i in self.ready]
        if not self.deck:
            self.deck = valid
            if self.order == 'random':
                random.shuffle(self.deck)
            if len(self.deck) > 1 and self.deck[0] in self.current_ids:
                self.deck.append(self.deck.pop(0))
        return self.deck.pop(0) if self.deck else None

    async def _advance(self) -> None:
        if self._display_lock.locked():
            return
        async with self._display_lock:
            first = self._next()
            if first is None:
                return
            second = self._next() if self.render_mode == 'combine' and len(self.ready) > 1 else None
            if second == first:
                second = self._next() if len(self.ready) > 1 else None
            try:
                raw = await self.hass.async_add_executor_job(self.cache.read, first)
                raw2 = await self.hass.async_add_executor_job(self.cache.read, second) if second else None
                image, combined = await self.hass.async_add_executor_job(render_slide, raw, raw2, self.render_mode)
            except (OSError, ValueError) as err:
                _LOGGER.warning('Cannot render cached image %s: %s', first, err)
                return
            if second and not combined:
                self.deck.insert(0, second)
            self.current = image
            self.current_ids = [first, second] if combined and second else [first]
            self._attr_image_last_updated = dt_util.utcnow()
            self._write_state()
