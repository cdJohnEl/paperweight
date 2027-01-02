"""A page as plain data: file path -> bytes, plus what it costs to send."""

from __future__ import annotations

import hashlib
import io
import posixpath
import zipfile
from functools import lru_cache
from pathlib import Path

import brotli

MAX_FILES = 400
MAX_BYTES = 40 * 1024 * 1024
REQUEST_OVERHEAD = 300  # headers for one request and its response, in bytes

TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".json": "application/json",
    ".svg": "image/svg+xml",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".avif": "image/avif",
    ".woff2": "font/woff2",
    ".woff": "font/woff",
    ".ttf": "font/ttf",
    ".otf": "font/otf",
}
COMPRESSIBLE = {".html", ".css", ".js", ".json", ".svg", ".ttf", ".otf"}


class BadBundle(ValueError):
    """The bundle cannot be judged at all."""


@lru_cache(maxsize=4096)
def _brotli_size(data: bytes) -> int:
    return len(brotli.compress(data, quality=11))


def wire_size(path: str, data: bytes) -> int:
    """Bytes on the network for one request, as a well-configured host sends it."""
    ext = posixpath.splitext(path)[1].lower()
    body = min(len(data), _brotli_size(data)) if ext in COMPRESSIBLE else len(data)
    return body + REQUEST_OVERHEAD


class Bundle(dict[str, bytes]):
    """Files of one page. The entry point is always ``index.html``."""

    def check(self) -> Bundle:
        if "index.html" not in self:
            raise BadBundle("there is no index.html")
        if len(self) > MAX_FILES:
            raise BadBundle(f"more than {MAX_FILES} files")
        if sum(map(len, self.values())) > MAX_BYTES:
            raise BadBundle("the files are too large in total")
        for path in self:
            clean = posixpath.normpath(path)
            if clean != path or path.startswith(("/", "..")) or "\\" in path:
                raise BadBundle(f"unsafe path: {path!r}")
            if posixpath.splitext(path)[1].lower() not in TYPES:
                raise BadBundle(f"file type not allowed: {path}")
        return self

    @property
    def digest(self) -> str:
        """Hash of names and contents, independent of how the bundle was packed."""
        h = hashlib.sha256()
        for path in sorted(self):
            name = path.encode()
            h.update(len(name).to_bytes(4, "big") + name)
            h.update(hashlib.sha256(self[path]).digest())
        return h.hexdigest()

    @classmethod
    def from_dir(cls, root: str | Path) -> Bundle:
        root = Path(root)
        return cls(
            (p.relative_to(root).as_posix(), p.read_bytes()) for p in sorted(root.rglob("*")) if p.is_file()
        ).check()

    def to_dir(self, root: str | Path) -> None:
        self.check()
        for path, data in self.items():
            target = Path(root) / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)

    @classmethod
    def from_zip(cls, blob: bytes) -> Bundle:
        """Unpack in memory. Declared sizes are checked before anything is inflated."""
        try:
            with zipfile.ZipFile(io.BytesIO(blob)) as z:
                files = [i for i in z.infolist() if not i.is_dir()]
                if len(files) > MAX_FILES or sum(i.file_size for i in files) > MAX_BYTES:
                    raise BadBundle("the archive is too large")
                if len({i.filename for i in files}) != len(files):
                    raise BadBundle("the archive repeats a file name")
                return cls((i.filename, z.read(i)) for i in files).check()
        except (zipfile.BadZipFile, RuntimeError, NotImplementedError, EOFError) as e:
            raise BadBundle(f"not a readable zip: {e}") from None

    def to_zip(self) -> bytes:
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
            for path in sorted(self):
                z.writestr(zipfile.ZipInfo(path), self[path], zipfile.ZIP_DEFLATED)
        return out.getvalue()
