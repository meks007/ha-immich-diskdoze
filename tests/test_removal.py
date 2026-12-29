"""Offline tests for config-entry cache removal."""
import asyncio
import importlib.util
from pathlib import Path
import tempfile
import threading
import types
import unittest
from unittest.mock import patch

from test_core import FakeEntry, FakeHass, cache_mod, jpeg, stub, ID1

const = stub('homeassistant.const')
const.CONF_API_KEY = 'api_key'
const.CONF_HOST = 'host'
const.Platform = types.SimpleNamespace(IMAGE='image')
stub('homeassistant.helpers.aiohttp_client').async_get_clientsession = lambda hass: None
spec = importlib.util.spec_from_file_location(
    'immich_diskdoze._entrypoint',
    Path(__file__).resolve().parents[1] / 'custom_components/immich_diskdoze/__init__.py',
)
spec.submodule_search_locations = None
entrypoint = importlib.util.module_from_spec(spec)
spec.loader.exec_module(entrypoint)


class RemovalTests(unittest.IsolatedAsyncioTestCase):
    async def test_removal_isolated_and_missing_safe(self):
        with tempfile.TemporaryDirectory() as root:
            hass = FakeHass(root)
            entry = FakeEntry(None)
            entry_path = Path(hass.config.path('.storage', 'immich_diskdoze', entry.entry_id))
            other = entry_path.parent / 'entry-2'
            preview = cache_mod.Cache(str(entry_path), 'preview')
            fullsize = cache_mod.Cache(str(entry_path), 'fullsize')
            preview.write(ID1, jpeg())
            fullsize.write(ID1, jpeg())
            cache_mod.Cache(str(other), 'preview').write(ID1, jpeg())
            await entrypoint.async_remove_entry(hass, entry)
            self.assertFalse(entry_path.exists())
            self.assertTrue((other / 'preview' / (ID1 + '.image')).exists())
            await entrypoint.async_remove_entry(hass, entry)
            preview.write(ID1, jpeg())
            fullsize.save([], {})
            self.assertFalse(entry_path.exists())

    async def test_unload_preserves_cache(self):
        with tempfile.TemporaryDirectory() as root:
            hass = FakeHass(root)
            entry = FakeEntry(None)
            path = Path(hass.config.path('.storage', 'immich_diskdoze', entry.entry_id))
            cache_mod.Cache(str(path), 'preview').write(ID1, jpeg())
            async def unload(entry, platforms):
                return True
            hass.config_entries = types.SimpleNamespace(async_unload_platforms=unload)
            self.assertTrue(await entrypoint.async_unload_entry(hass, entry))
            self.assertTrue(path.exists())

    async def test_removal_waits_for_inflight_write(self):
        with tempfile.TemporaryDirectory() as root:
            hass = FakeHass(root)
            entry = FakeEntry(None)
            path = Path(hass.config.path('.storage', 'immich_diskdoze', entry.entry_id))
            cache = cache_mod.Cache(str(path), 'preview')
            started, release = threading.Event(), threading.Event()
            original = cache._atomic
            def delayed(*args):
                started.set()
                if not release.wait(5):
                    raise TimeoutError('write was not released')
                original(*args)
            with patch.object(cache, '_atomic', side_effect=delayed):
                write = asyncio.create_task(asyncio.to_thread(cache.write, ID1, jpeg()))
                self.assertTrue(await asyncio.to_thread(started.wait, 5))
                remove = asyncio.create_task(entrypoint.async_remove_entry(hass, entry))
                await asyncio.sleep(0.05)
                self.assertFalse(remove.done())
                release.set()
                await asyncio.gather(write, remove)
            self.assertFalse(path.exists())
            await asyncio.to_thread(cache.write, ID1, jpeg())
            self.assertFalse(path.exists())

    async def test_removal_failure_is_not_silenced(self):
        with tempfile.TemporaryDirectory() as root:
            hass, entry = FakeHass(root), FakeEntry(None)
            path = Path(hass.config.path('.storage', 'immich_diskdoze', entry.entry_id))
            cache_mod.Cache(str(path), 'preview').write(ID1, jpeg())
            with patch.object(cache_mod.shutil, 'rmtree', side_effect=PermissionError('denied')):
                with self.assertRaises(PermissionError):
                    await entrypoint.async_remove_entry(hass, entry)
            await entrypoint.async_remove_entry(hass, entry)
            self.assertFalse(path.exists())
