"""Minimal asynchronous Immich API client."""
from __future__ import annotations

import asyncio
import uuid
from urllib.parse import parse_qs, urljoin, urlsplit

import aiohttp


class ImmichError(Exception):
    """The server returned an error or invalid data."""


class AuthenticationError(ImmichError):
    """The API key is invalid or lacks permission."""


def normalize_host(value: str) -> str:
    """Accept only an HTTP(S) origin, optionally followed by a reverse-proxy path."""
    value = value.strip().rstrip('/')
    parts = urlsplit(value)
    if (parts.scheme not in ('http', 'https') or not parts.hostname or parts.username
            or parts.password or parts.query or parts.fragment):
        raise ValueError('Enter an http(s) URL without credentials, query, or fragment')
    try:
        _ = parts.port
    except ValueError as exc:
        raise ValueError('Invalid port') from exc
    return value


def valid_id(value: object) -> bool:
    """Reject unsafe path components and malformed API asset IDs."""
    try:
        return isinstance(value, str) and str(uuid.UUID(value)) == value.lower()
    except (ValueError, AttributeError):
        return False


class ImmichClient:
    """Use Home Assistant's shared session; never expose or log the API key."""
    def __init__(self, session: aiohttp.ClientSession, host: str, api_key: str):
        self.session = session
        self.host = normalize_host(host)
        self.headers = {'x-api-key': api_key, 'Accept': 'application/json'}

    async def request(self, method: str, path: str, *, payload=None, binary=False):
        url = self.host + '/api' + path
        initial = urlsplit(url)
        segments = initial.path.split('/')
        allow_redirect = (method == 'GET' and binary and len(segments) >= 3
                          and segments[-3] == 'assets' and valid_id(segments[-2])
                          and segments[-1] == 'thumbnail'
                          and parse_qs(initial.query).get('size') == ['fullsize'])
        allowed_paths = {initial.path, initial.path.rsplit('/', 1)[0] + '/original'}
        visited = {url}
        try:
            for _ in range(4):
                async with self.session.request(
                    method, url, headers=({**self.headers, 'Accept': 'image/*'} if binary else self.headers),
                    json=payload, timeout=aiohttp.ClientTimeout(total=45),
                    allow_redirects=False,
                ) as response:
                    if response.status in (301, 302, 303, 307, 308) and allow_redirect:
                        location = response.headers.get('Location')
                        if not location:
                            raise ImmichError('Image redirect has no destination')
                        target = urljoin(url, location)
                        parts = urlsplit(target)
                        default_ports = {'http': 80, 'https': 443}
                        if (parts.scheme != initial.scheme or parts.hostname != initial.hostname
                                or (parts.port or default_ports.get(parts.scheme)) != (initial.port or default_ports.get(initial.scheme))
                                or parts.username is not None or parts.password is not None or parts.fragment
                                or parts.path not in allowed_paths
                                or (parts.path == initial.path and parse_qs(parts.query).get('size') != ['preview'])):
                            raise ImmichError('Unsafe or unexpected image redirect rejected')
                        if target in visited:
                            raise ImmichError('Repeated image redirect')
                        visited.add(target)
                        url = target
                        continue
                    if response.status in (401, 403):
                        raise AuthenticationError(f'Immich returned HTTP {response.status}; check API key and permissions (fullsize may require asset.download)')
                    if response.status != 200:
                        raise ImmichError(f'Immich returned HTTP {response.status} for {path.split("?")[0]}')
                    if binary:
                        if not response.content_type.startswith('image/'):
                            raise ImmichError(f'Unexpected image content type: {response.content_type}')
                        if response.content_length is not None and response.content_length > 30 * 1024 * 1024:
                            raise ImmichError('Image exceeds the 30 MiB per-image limit')
                        data = bytearray()
                        async for chunk in response.content.iter_chunked(65536):
                            data.extend(chunk)
                            if len(data) > 30 * 1024 * 1024:
                                raise ImmichError('Image exceeds the 30 MiB per-image limit')
                        if not data:
                            raise ImmichError('Empty image')
                        return bytes(data)
                    return await response.json(content_type=None)
            raise ImmichError('Too many image redirects')
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as err:
            raise ImmichError(f'Communication with Immich failed: {type(err).__name__}') from err

    async def albums(self) -> list[dict]:
        result = await self.request('GET', '/albums')
        if not isinstance(result, list):
            raise ImmichError('Invalid album list')
        return [a for a in result if isinstance(a, dict) and valid_id(a.get('id')) and isinstance(a.get('albumName'), str)]

    async def assets(self, source: str, *, first_page_only: bool = False) -> list[dict]:
        """Use Immich 3.2+ structured search and fail closed on invalid cursors."""
        if source != 'favorites' and not valid_id(source):
            raise ImmichError('Invalid album ID')
        filters = {'type': {'eq': 'IMAGE'}, 'trashedAt': {'eq': None}}
        if source == 'favorites':
            filters['isFavorite'] = {'eq': True}
        else:
            filters['albumIds'] = {'any': [source]}
        body = {'filter': filters, 'size': 1000}
        results, seen_assets, seen_cursors = [], set(), set()
        for _ in range(10000):
            result = await self.request('POST', '/search/metadata', payload=body.copy())
            try:
                group = result['assets']
                items = group['items']
                next_cursor = group['nextCursor']
                if not isinstance(items, list):
                    raise TypeError
            except (TypeError, KeyError) as err:
                raise ImmichError('Invalid search response; Immich 3.2 or newer is required') from err
            for item in items:
                if not isinstance(item, dict) or not valid_id(item.get('id')):
                    raise ImmichError('Invalid asset in metadata response')
                if item.get('type', 'IMAGE') != 'IMAGE' or item['id'] in seen_assets:
                    continue
                seen_assets.add(item['id'])
                results.append({'id': item['id'], 'revision': str(item.get('thumbhash') or item.get('updatedAt') or '')})
            if next_cursor is None or first_page_only:
                return results
            if not isinstance(next_cursor, str) or not next_cursor or next_cursor in seen_cursors:
                raise ImmichError('Invalid or repeated search cursor')
            seen_cursors.add(next_cursor)
            body['cursor'] = next_cursor
        raise ImmichError('Too many pages')

    async def image(self, asset_id: str, size: str) -> bytes:
        if not valid_id(asset_id) or size not in ('preview', 'fullsize'):
            raise ImmichError('Invalid image request')
        return await self.request('GET', f'/assets/{asset_id}/thumbnail?size={size}', binary=True)
