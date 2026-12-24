"""How answers are locked, opened and fetched.

    block 0 ......... LOCK_AFTER ..... + SEED_DELAY ............... ROUND
    miners lock a hash |  seed block fixes the checks | judge, set weights

A miner locks one hash per round. It covers a manifest naming the miner's own
hotkey and the digest of every answer, so a copied hash is worthless and an
answer cannot be swapped after the checks are known.
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import socket
import urllib.request
from dataclasses import dataclass
from urllib.parse import urlsplit

from .bundle import MAX_BYTES, BadBundle, Bundle

VERSION = "pw1"
ROUND = 360  # blocks, one default tempo
LOCK_AFTER = 240
SEED_DELAY = 3
MAX_MANIFEST = 64 * 1024
TIMEOUT = 20


@dataclass(frozen=True)
class Clock:
    """Block arithmetic for one round."""

    number: int

    @classmethod
    def at(cls, block: int) -> Clock:
        return cls(block // ROUND)

    @property
    def start(self) -> int:
        return self.number * ROUND

    @property
    def lock_block(self) -> int:
        """The last block at which a commitment still counts."""
        return self.start + LOCK_AFTER

    @property
    def seed_block(self) -> int:
        return self.lock_block + SEED_DELAY


@dataclass(frozen=True)
class Lock:
    """What a miner writes on chain."""

    round: int
    digest: str
    url: str

    def encode(self) -> str:
        return "|".join((VERSION, str(self.round), self.digest, self.url))

    @classmethod
    def decode(cls, text: str) -> Lock | None:
        parts = text.split("|", 3)
        if len(parts) != 4 or parts[0] != VERSION or not parts[1].isdigit():
            return None
        if len(parts[2]) != 64 or not set(parts[2]) <= set("0123456789abcdef"):
            return None
        return cls(int(parts[1]), parts[2], parts[3].rstrip("/"))


def manifest(round_number: int, hotkey: str, answers: dict[str, Bundle]) -> bytes:
    body = {"round": round_number, "hotkey": hotkey, "pages": {p: b.digest for p, b in sorted(answers.items())}}
    return json.dumps(body, sort_keys=True, separators=(",", ":")).encode()


def digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


class Unopened(ValueError):
    """The miner locked something but did not deliver it."""


class Fetcher:
    """Downloads from miners. Addresses come from strangers, so private hosts are refused."""

    def __init__(self, allow_private: bool = False):
        self.allow_private = allow_private
        no_redirect = type("NoRedirect", (urllib.request.HTTPRedirectHandler,), {"redirect_request": lambda *_: None})
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), no_redirect())

    def get(self, url: str, limit: int) -> bytes:
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise Unopened("the address is not http or https")
        if not self.allow_private:
            for info in socket.getaddrinfo(parts.hostname, None):
                if not ipaddress.ip_address(info[4][0]).is_global:
                    raise Unopened("the address is not public")
        with self._opener.open(url, timeout=TIMEOUT) as reply:
            raw = reply.read(limit + 1)
        if len(raw) > limit:
            raise Unopened("the download is too large")
        return raw


def open_lock(lock: Lock, hotkey: str, pages: list[str], fetch) -> dict[str, Bundle]:
    """Fetch and verify every answer behind a lock. ``fetch(url, limit)`` returns bytes."""
    try:
        raw = fetch(f"{lock.url}/{lock.round}/manifest.json", MAX_MANIFEST)
        if digest(raw) != lock.digest:
            raise Unopened("the manifest does not match the locked hash")
        body = json.loads(raw)
        if body.get("hotkey") != hotkey or body.get("round") != lock.round:
            raise Unopened("the manifest belongs to another miner or round")
        promised = body["pages"]
    except Unopened:
        raise
    except (OSError, ValueError, KeyError, AttributeError) as e:
        raise Unopened(f"could not open the lock: {type(e).__name__}") from None

    answers = {}
    for page in pages:
        if page not in promised:
            continue
        try:
            bundle = Bundle.from_zip(fetch(f"{lock.url}/{lock.round}/{page}.zip", MAX_BYTES))
        except (OSError, BadBundle, Unopened):
            continue  # one bad answer does not void the others
        if bundle.digest == promised[page]:
            answers[page] = bundle
    return answers
