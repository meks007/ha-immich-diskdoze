"""Persistent on-disk cache. All functions are blocking; call from an executor."""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import threading
from pathlib import Path

from PIL import Image, UnidentifiedImageError
from io import BytesIO

from .client import valid_id


class _EntryCacheState:
    def __init__(self):
        self.lock = threading.Lock()
        self.removed = False


_states_lock = threading.Lock()
_states: dict[Path, _EntryCacheState] = {}


def _entry_state(root: Path) -> _EntryCacheState:
    with _states_lock:
        return _states.setdefault(root, _EntryCacheState())


def remove_entry_cache(root: str) -> None:
    """Remove an entry's cache after any in-flight writes have finished."""
    path = Path(root)
    with _states_lock:
        state = _states.setdefault(path, _EntryCacheState())
        with state.lock:
            state.removed = True
            try:
                shutil.rmtree(path)
            except FileNotFoundError:
                pass
            del _states[path]


class Cache:
    """One isolated directory per config entry and rendition."""
    def __init__(self, root: str, size: str):
        if size not in ('preview', 'fullsize'):
            raise ValueError('Invalid rendition')
        self._state = _entry_state(Path(root))
        self.root = Path(root) / size
        self.index = self.root / 'index.json'

    def _file(self, asset_id: str) -> Path:
        if not valid_id(asset_id):
            raise ValueError('Invalid asset ID')
        return self.root / (asset_id + '.image')

    def load(self) -> tuple[list[dict], dict[str, str]]:
        try:
            state = json.loads(self.index.read_text(encoding='utf-8'))
            assets, versions = state['assets'], state['versions']
            if not isinstance(assets, list) or not isinstance(versions, dict):
                raise ValueError('Invalid cache index')
            clean = [{'id': a['id'], 'revision': str(a.get('revision', ''))} for a in assets
                     if isinstance(a, dict) and valid_id(a.get('id'))]
            return clean, {k: str(v) for k, v in versions.items() if valid_id(k)}
        except (OSError, ValueError, KeyError, TypeError):
            return [], {}

    def save(self, assets: list[dict], versions: dict[str, str]) -> None:
        with self._state.lock:
            if self._state.removed:
                return
            self.root.mkdir(parents=True, exist_ok=True)
            self._atomic(self.index, json.dumps({'version': 1, 'assets': assets, 'versions': versions}, separators=(',', ':')).encode())

    def exists(self, asset_id: str) -> bool:
        return self._file(asset_id).is_file() and self._file(asset_id).stat().st_size > 0

    def read(self, asset_id: str) -> bytes:
        return self._file(asset_id).read_bytes()

    def write(self, asset_id: str, data: bytes) -> None:
        # Validate before replacement so a bad response cannot destroy a good image.
        try:
            with Image.open(BytesIO(data)) as img:
                img.verify()
        except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError) as err:
            raise ValueError('Invalid or unsafe image') from err
        with self._state.lock:
            if self._state.removed:
                return
            self.root.mkdir(parents=True, exist_ok=True)
            self._atomic(self._file(asset_id), data)

    @staticmethod
    def _atomic(path: Path, data: bytes) -> None:
        fd, tmp = tempfile.mkstemp(prefix='.tmp-', dir=path.parent)
        try:
            with os.fdopen(fd, 'wb') as stream:
                stream.write(data)
            os.replace(tmp, path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
