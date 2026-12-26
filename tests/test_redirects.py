"""Exercise Immich redirects using local HTTP servers, without a live Immich."""
import unittest
from aiohttp import ClientSession, web
from test_core import ID1, client_mod, jpeg

class RedirectTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.requests = []
        self.routes = {}
        self.leaked = []
        async def handler(request):
            self.requests.append((request.path_qs, request.headers.get('x-api-key')))
            status, headers, body = self.routes.get(request.path_qs, (200, {'Content-Type': 'image/jpeg'}, jpeg()))
            return web.Response(status=status, headers=headers, body=body)
        async def other(request):
            self.leaked.append(request.headers.get('x-api-key'))
            return web.Response(body=jpeg(), content_type='image/jpeg')
        async def start(handler):
            app = web.Application()
            app.router.add_route('*', '/{tail:.*}', handler)
            runner = web.AppRunner(app)
            await runner.setup()
            site = web.TCPSite(runner, '127.0.0.1', 0)
            await site.start()
            self.addAsyncCleanup(runner.cleanup)
            return site._server.sockets[0].getsockname()[1]
        self.port = await start(handler)
        self.other_port = await start(other)
        self.session = ClientSession()
        self.addAsyncCleanup(self.session.close)
        self.client = client_mod.ImmichClient(self.session, f'http://127.0.0.1:{self.port}/proxy', 'secret')
        self.base = f'/proxy/api/assets/{ID1}'
        self.full = f'{self.base}/thumbnail?size=fullsize'

    async def test_relative_original_302_and_307(self):
        for status in (302, 307):
            self.routes[self.full] = (status, {'Location': 'original?'}, b'')
            self.assertEqual(await self.client.image(ID1, 'fullsize'), jpeg())
            self.assertEqual(self.requests[-1], (self.base + '/original', 'secret'))

    async def test_preview_fallback_and_preview_regression(self):
        self.routes[self.full] = (302, {'Location': f'{self.base}/thumbnail?size=preview'}, b'')
        self.assertEqual(await self.client.image(ID1, 'fullsize'), jpeg())
        self.assertEqual(await self.client.image(ID1, 'preview'), jpeg())
        self.routes[f'{self.base}/thumbnail?size=preview'] = (302, {'Location': 'original'}, b'')
        with self.assertRaises(client_mod.ImmichError):
            await self.client.image(ID1, 'preview')

    async def test_redirect_403_reports_permissions(self):
        self.routes[self.full] = (302, {'Location': 'original'}, b'')
        self.routes[self.base + '/original'] = (403, {}, b'')
        with self.assertRaisesRegex(client_mod.AuthenticationError, 'asset.download'):
            await self.client.image(ID1, 'fullsize')

    async def test_cross_origin_and_wrong_path_never_requested(self):
        for location in (f'http://127.0.0.1:{self.other_port}/original', '/proxy/api/albums', f'//evil.example/{ID1}/original'):
            self.requests.clear()
            self.routes[self.full] = (302, {'Location': location}, b'')
            with self.assertRaises(client_mod.ImmichError):
                await self.client.image(ID1, 'fullsize')
            self.assertEqual(len(self.requests), 1)
            self.assertEqual(self.leaked, [])

    async def test_redirect_loop_and_limit(self):
        self.routes[self.full] = (302, {'Location': 'original'}, b'')
        self.routes[self.base + '/original'] = (302, {'Location': 'original'}, b'')
        with self.assertRaisesRegex(client_mod.ImmichError, 'Repeated'):
            await self.client.image(ID1, 'fullsize')
        self.routes[self.base + '/original'] = (302, {'Location': 'original?n=1'}, b'')
        self.routes[self.base + '/original?n=1'] = (302, {'Location': 'original?n=2'}, b'')
        self.routes[self.base + '/original?n=2'] = (302, {'Location': 'original?n=3'}, b'')
        with self.assertRaisesRegex(client_mod.ImmichError, 'Too many'):
            await self.client.image(ID1, 'fullsize')

    async def test_redirected_image_size_limit(self):
        self.routes[self.full] = (302, {'Location': 'original'}, b'')
        self.routes[self.base + '/original'] = (200, {'Content-Type': 'image/jpeg'}, b'x' * (30 * 1024 * 1024 + 1))
        with self.assertRaisesRegex(client_mod.ImmichError, '30 MiB'):
            await self.client.image(ID1, 'fullsize')
