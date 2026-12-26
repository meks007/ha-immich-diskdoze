"""Offline unit tests; no Home Assistant instance or live Immich required."""
import asyncio
import importlib
import io
import json
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import patch
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
# Import individual modules without importing the Home Assistant integration entry point.
pkg = types.ModuleType('immich_diskdoze')
pkg.__path__ = [str(ROOT / 'custom_components' / 'immich_diskdoze')]
sys.modules['immich_diskdoze'] = pkg
client_mod = importlib.import_module('immich_diskdoze.client')
cache_mod = importlib.import_module('immich_diskdoze.cache')
render_mod = importlib.import_module('immich_diskdoze.render')
ID1 = '11111111-1111-4111-8111-111111111111'
ID2 = '22222222-2222-4222-8222-222222222222'
ID3 = '33333333-3333-4333-8333-333333333333'

def jpeg(width=60, height=100, color='red'):
    out = io.BytesIO()
    Image.new('RGB', (width, height), color).save(out, 'JPEG')
    return out.getvalue()

class ClientTests(unittest.IsolatedAsyncioTestCase):
    async def test_structured_cursor_and_favorites(self):
        c = client_mod.ImmichClient(None, 'http://example.test:2283/', 'secret')
        requests = []
        async def req(method, path, *, payload, **kw):
            requests.append(payload)
            if len(requests) == 1:
                return {'assets': {'items': [{'id': ID1, 'type': 'IMAGE', 'thumbhash': 'a'}], 'nextCursor': 'cursor-2'}}
            return {'assets': {'items': [{'id': ID2, 'type': 'IMAGE'}], 'nextCursor': None}}
        c.request = req
        items = await c.assets('favorites')
        self.assertEqual([x['id'] for x in items], [ID1, ID2])
        self.assertEqual(requests[0]['filter']['isFavorite'], {'eq': True})
        self.assertEqual(requests[0]['filter']['trashedAt'], {'eq': None})
        self.assertEqual(requests[1]['cursor'], 'cursor-2')
        self.assertNotIn('page', requests[1])

    async def test_album_filter_and_unsupported_server(self):
        c = client_mod.ImmichClient(None, 'https://example.test', 'secret')
        async def req(method, path, *, payload, **kw):
            self.assertEqual(payload['filter']['albumIds'], {'any': [ID1]})
            return {'assets': {'items': [], 'nextPage': None}}
        c.request = req
        with self.assertRaises(client_mod.ImmichError):
            await c.assets(ID1)

    async def test_pagination_loop_is_error(self):
        c = client_mod.ImmichClient(None, 'https://example.test', 'secret')
        async def req(*args, **kw):
            return {'assets': {'items': [], 'nextCursor': 'same'}}
        c.request = req
        with self.assertRaises(client_mod.ImmichError):
            await c.assets(ID1)

    async def test_first_page_only(self):
        c = client_mod.ImmichClient(None, 'https://example.test', 'secret')
        calls = []
        async def req(*args, **kw):
            calls.append(kw)
            return {'assets': {'items': [{'id': ID1}], 'nextCursor': 'more'}}
        c.request = req
        await c.assets('favorites', first_page_only=True)
        self.assertEqual(len(calls), 1)

    async def test_http_status_redirects_and_secret_handling(self):
        class Response:
            status = 401
            content_type = 'application/json'
            content_length = 0
            async def __aenter__(self): return self
            async def __aexit__(self, *args): return False
        class Session:
            def request(self, method, url, **kwargs):
                self.kwargs = kwargs
                return Response()
        session = Session()
        c = client_mod.ImmichClient(session, 'https://example.test', 'private-key')
        with self.assertRaises(client_mod.AuthenticationError) as err:
            await c.albums()
        self.assertNotIn('private-key', str(err.exception))
        self.assertFalse(session.kwargs['allow_redirects'])
        self.assertEqual(session.kwargs['headers']['x-api-key'], 'private-key')

    async def test_declared_oversized_image_rejected(self):
        class Response:
            status = 200
            content_type = 'image/jpeg'
            content_length = 31 * 1024 * 1024
            async def __aenter__(self): return self
            async def __aexit__(self, *args): return False
        class Session:
            def request(self, *args, **kwargs): return Response()
        c = client_mod.ImmichClient(Session(), 'https://example.test', 'key')
        with self.assertRaises(client_mod.ImmichError):
            await c.image(ID1, 'preview')

    def test_validate_url_and_ids(self):
        for host in ('file:///etc/passwd', 'https://user:pw@example.com', 'https://a/?query=1', 'https://a:invalid'):
            with self.assertRaises(ValueError):
                client_mod.normalize_host(host)
        self.assertEqual(client_mod.normalize_host(' https://example.com/proxy/ '), 'https://example.com/proxy')
        self.assertFalse(client_mod.valid_id('../../secret'))

class CacheRenderTests(unittest.TestCase):
    def test_cache_survives_reload_and_bad_data(self):
        with tempfile.TemporaryDirectory() as root:
            c = cache_mod.Cache(root, 'preview')
            photo = jpeg()
            c.write(ID1, photo)
            c.save([{'id': ID1, 'revision': 'v1'}], {ID1: 'v1'})
            with self.assertRaises(ValueError):
                c.write(ID1, b'not an image')
            other = cache_mod.Cache(root, 'preview')
            self.assertEqual(other.read(ID1), photo)
            self.assertEqual(other.load()[1], {ID1: 'v1'})
            with self.assertRaises(ValueError):
                other.read('../bad')

    def test_renditions_are_isolated(self):
        with tempfile.TemporaryDirectory() as root:
            preview = cache_mod.Cache(root, 'preview')
            preview.write(ID1, jpeg())
            self.assertFalse(cache_mod.Cache(root, 'fullsize').exists(ID1))

    def test_render_modes(self):
        portrait, other = jpeg(), jpeg(color='blue')
        for mode, second, combined in [('combine', other, True), ('combine', jpeg(100, 50), False), ('crop', None, False), ('contain', None, False)]:
            result, actual = render_mod.render_slide(portrait, second, mode, size=(200, 150))
            self.assertEqual(actual, combined)
            with Image.open(io.BytesIO(result)) as image:
                self.assertEqual(image.format, 'JPEG')
                if mode in ('combine', 'crop') and (combined or mode == 'crop'):
                    self.assertEqual(image.size, (200, 150))

# Stub only the small HA surface required to exercise the lifecycle and sync.
def stub(name):
    if name not in sys.modules:
        m = types.ModuleType(name)
        m.__path__ = []
        sys.modules[name] = m
    return sys.modules[name]

for name in ['homeassistant', 'homeassistant.components', 'homeassistant.components.image', 'homeassistant.config_entries', 'homeassistant.core', 'homeassistant.helpers', 'homeassistant.helpers.entity_platform', 'homeassistant.helpers.event', 'homeassistant.util', 'homeassistant.util.dt']:
    stub(name)
class FakeImageEntity:
    def __init__(self, hass):
        self.hass = hass
        self.entity_id = 'image.test'
        self.writes = 0
    async def async_added_to_hass(self): pass
    def async_on_remove(self, callback): pass
    def async_write_ha_state(self): self.writes += 1
stub('homeassistant.components.image').ImageEntity = FakeImageEntity
stub('homeassistant.config_entries').ConfigEntry = type('ConfigEntry', (), {})
stub('homeassistant.core').HomeAssistant = type('HomeAssistant', (), {})
stub('homeassistant.core').callback = lambda f: f
stub('homeassistant.helpers.entity_platform').AddEntitiesCallback = object
stub('homeassistant.helpers.event').async_track_time_interval = lambda *a: (lambda: None)
from datetime import datetime, timezone
stub('homeassistant.util.dt').utcnow = lambda: datetime.now(timezone.utc)
image_mod = importlib.import_module('immich_diskdoze.image')

class FakeConfig:
    def __init__(self, root): self.root = root
    def path(self, *parts): return str(Path(self.root, *parts))
class FakeHass:
    def __init__(self, root): self.config = FakeConfig(root)
    async def async_add_executor_job(self, func, *args): return await asyncio.to_thread(func, *args)
class FakeEntry:
    def __init__(self, client, options=None):
        self.runtime_data = client
        self.data = {'source': 'favorites', 'source_name': 'Favorites'}
        self.options = options or {'sync_hours': 0, 'render': 'contain'}
        self.entry_id = 'entry-1'
        self.tasks = []
        self.reauth = False
    def async_create_background_task(self, hass, coro, name):
        task = asyncio.create_task(coro)
        self.tasks.append(task)
        return task
    def async_start_reauth(self, hass): self.reauth = True
class FakeClient:
    def __init__(self, assets, data=None, fail=False):
        self.items = assets
        self.data = data or jpeg()
        self.downloads = []
        self.fail = fail
    async def assets(self, source):
        if self.fail: raise client_mod.ImmichError('offline')
        return self.items
    async def image(self, asset_id, size):
        self.downloads.append(asset_id)
        return self.data

class SyncTests(unittest.IsolatedAsyncioTestCase):
    async def test_preload_restart_and_offline_playback(self):
        with tempfile.TemporaryDirectory() as root:
            items = [{'id': ID1, 'revision': 'one'}, {'id': ID2, 'revision': 'two'}]
            c = FakeClient(items)
            e = FakeEntry(c)
            entity = image_mod.PreloadedImage(FakeHass(root), e)
            await entity._run()
            self.assertEqual(set(c.downloads), {ID1, ID2})
            self.assertEqual(entity.status, 'ready')
            self.assertIsNotNone(await entity.async_image())
            offline = FakeClient(items, fail=True)
            restored = image_mod.PreloadedImage(FakeHass(root), FakeEntry(offline))
            await restored._run()
            self.assertEqual(restored.status, 'error')
            self.assertEqual(len(restored.ready), 2)
            await restored._advance()
            self.assertIsNotNone(await restored.async_image())
            self.assertEqual(offline.downloads, [])

    async def test_unchanged_files_not_redownloaded_and_changed_version_is(self):
        with tempfile.TemporaryDirectory() as root:
            items = [{'id': ID1, 'revision': 'one'}, {'id': ID2, 'revision': 'two'}]
            first = FakeClient(items)
            await image_mod.PreloadedImage(FakeHass(root), FakeEntry(first))._run()
            again = FakeClient([{'id': ID1, 'revision': 'new'}, items[1]])
            entity = image_mod.PreloadedImage(FakeHass(root), FakeEntry(again))
            await entity._run()
            self.assertEqual(again.downloads, [ID1])

    async def test_failed_download_preserves_old_image_and_records_partial(self):
        with tempfile.TemporaryDirectory() as root:
            c = FakeClient([{'id': ID1, 'revision': 'old'}])
            await image_mod.PreloadedImage(FakeHass(root), FakeEntry(c))._run()
            broken = FakeClient([{'id': ID1, 'revision': 'new'}], data=b'bad')
            entity = image_mod.PreloadedImage(FakeHass(root), FakeEntry(broken))
            await entity._run()
            self.assertEqual(entity.status, 'partial')
            self.assertEqual(entity.versions[ID1], 'old')
            self.assertIsNotNone(await entity.async_image())

    async def test_auth_failure_preserves_cache_and_starts_reauth(self):
        with tempfile.TemporaryDirectory() as root:
            class Auth(FakeClient):
                async def assets(self, source): raise client_mod.AuthenticationError('forbidden')
            e = FakeEntry(Auth([]))
            entity = image_mod.PreloadedImage(FakeHass(root), e)
            await entity._run()
            self.assertEqual(entity.status, 'authentication_error')
            self.assertTrue(e.reauth)

    async def test_setup_does_not_wait_for_network(self):
        with tempfile.TemporaryDirectory() as root:
            gate = asyncio.Event()
            class Slow(FakeClient):
                async def assets(self, source):
                    await gate.wait()
                    return []
            entry = FakeEntry(Slow([]))
            entity = image_mod.PreloadedImage(FakeHass(root), entry)
            await asyncio.wait_for(entity.async_added_to_hass(), timeout=0.1)
            self.assertEqual(len(entry.tasks), 1)
            gate.set()
            await asyncio.wait_for(entry.tasks[0], timeout=2)

    async def test_cancellation_stops_download_workers(self):
        with tempfile.TemporaryDirectory() as root:
            started, cancelled = asyncio.Event(), asyncio.Event()
            class SlowDownload(FakeClient):
                async def image(self, asset_id, size):
                    started.set()
                    try:
                        await asyncio.Event().wait()
                    finally:
                        cancelled.set()
            c = SlowDownload([{'id': ID1, 'revision': 'one'}])
            entity = image_mod.PreloadedImage(FakeHass(root), FakeEntry(c))
            task = asyncio.create_task(entity._run())
            await asyncio.wait_for(started.wait(), timeout=2)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            self.assertTrue(cancelled.is_set())

    async def test_pair_never_uses_same_asset_twice(self):
        with tempfile.TemporaryDirectory() as root:
            items = [{'id': ID1, 'revision': 'a'}, {'id': ID2, 'revision': 'b'}]
            entity = image_mod.PreloadedImage(FakeHass(root), FakeEntry(FakeClient(items), {'sync_hours': 0, 'render': 'combine', 'order': 'sequential'}))
            await entity._run()
            for _ in range(5):
                await entity._advance()
                if len(entity.current_ids) == 2:
                    self.assertNotEqual(entity.current_ids[0], entity.current_ids[1])

if __name__ == '__main__': unittest.main()
