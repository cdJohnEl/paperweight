"""Pass or fail, then weigh.

A submission has to be the same page in every way a visitor could notice.
There is no partial credit for a page that is almost right.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from playwright.sync_api import Error

from .bundle import BadBundle, Bundle
from .look import Look, compare
from .probes import Screen, screens
from .render import BrowserHost, State, Visit


@dataclass
class Verdict:
    ok: bool
    bytes: int = 0  # mean over the screens, what a visitor downloads
    reason: str = ""
    screen: str = ""
    looks: list[Look] = field(default_factory=list)
    visits: list[Visit] = field(default_factory=list, repr=False)

    @property
    def worst(self) -> float:
        return min((look.worst for look in self.looks), default=0.0)


HOST = re.compile(rb"(?:https?:)?//([a-z0-9-]+(?:\.[a-z0-9-]+)+)", re.IGNORECASE)
INLINE_CODE = re.compile(
    rb"<script\b[^>]*>(.*?)(?:</script|\Z)|\son[a-z]+\s*=\s*(\"[^\"]*\"|'[^']*'|[^\s>]+)", re.DOTALL | re.IGNORECASE
)


def _script_size(bundle: Bundle) -> int:
    """Bytes of code before compression: script files, inline scripts and event attributes."""
    size = 0
    for path, data in bundle.items():
        if path.endswith(".js"):
            size += len(data)
        elif path.endswith((".html", ".svg")):
            size += sum(len(a or b) for a, b in INLINE_CODE.findall(data))
    return size


def _hosts(bundle: Bundle) -> set[bytes]:
    """Every other server the page mentions, whether or not a check would reach it."""
    found: set[bytes] = set()
    for path, data in bundle.items():
        if path.endswith((".html", ".css", ".js", ".svg")):
            found.update(h.lower() for h in HOST.findall(data))
    return found


def _first_difference(a: str, b: str) -> str:
    old, new = a.split(), b.split()
    for i, (x, y) in enumerate(zip(old, new)):
        if x != y:
            around = " ".join(old[max(0, i - 2) : i + 1])
            return f'the words changed: "{around}" became "{" ".join(new[max(0, i - 2) : i + 1])}"'
    return "words are missing from the page" if len(new) < len(old) else "words were added to the page"


def _same_state(old: State, new: State) -> tuple[str, Look | None]:
    """Return why the states differ (empty if they do not), and how close they look."""
    for key, label in (
        ("title", "title"),
        ("lang", "language"),
        ("canonical", "canonical link"),
        ("meta", "meta tags"),
    ):
        if old.facts[key] != new.facts[key]:
            return f"the page {label} changed", None
    if old.facts["text"] != new.facts["text"]:
        return _first_difference(old.facts["text"], new.facts["text"]), None
    if old.facts["links"] != new.facts["links"]:
        return "the links changed", None
    if old.facts["fields"] != new.facts["fields"]:
        return "the form fields changed", None
    if old.aria != new.aria:
        return "a screen reader would hear a different page", None
    if old.pixels.shape != new.pixels.shape:
        (h1, w1), (h2, w2) = old.pixels.shape[:2], new.pixels.shape[:2]
        return f"the page is {w2} by {h2} instead of {w1} by {h1}", None
    look = compare(old.pixels, new.pixels)
    if not look.ok:
        x, y = look.where
        return f"it looks different, worst near {x}, {y}", look
    return "", look


class Judge:
    """Judges submissions for one page under one draw of checks."""

    def __init__(self, host: BrowserHost, original: Bundle, block_hash: str, page_id: str):
        self.host = host
        self.original = original
        self.screens: list[Screen] = screens(block_hash, page_id)
        self.reference: list[Visit] = [self._visit(original, s) for s in self.screens]
        self.walks = [s.steps(v.controls) for s, v in zip(self.screens, self.reference)]

    def _visit(self, bundle: Bundle, screen: Screen, *how) -> Visit:
        """A failed visit gets a second try, so one hiccup on this computer does not decide anything."""
        try:
            visit = self.host.visit(bundle, screen, *how)
            if visit.stuck is None:
                return visit
        except Error:
            pass
        return self.host.visit(bundle, screen, *how)

    @property
    def original_bytes(self) -> int:
        return round(sum(v.bytes for v in self.reference) / len(self.reference))

    def judge(self, bundle: Bundle) -> Verdict:
        try:
            bundle.check()
        except BadBundle as e:
            return Verdict(False, reason=str(e))
        if _script_size(bundle) > _script_size(self.original):
            return Verdict(False, reason="it carries more code than the original")
        if added := _hosts(bundle) - _hosts(self.original):
            return Verdict(False, reason=f"it points to another server: {min(added).decode()}")

        out = Verdict(True)
        for screen, reference, walk in zip(self.screens, self.reference, self.walks):
            out.screen = screen.name
            try:
                visit = self._visit(bundle, screen, walk, reference.limit)
            except Error as e:
                return self._fail(out, f"the page did not load: {str(e).splitlines()[0][:120]}")
            out.visits.append(visit)
            if len(visit.strays) > len(reference.strays):
                return self._fail(out, f"it asks for a file that is not in the bundle: {visit.strays[0]}")
            for i, old in enumerate(reference.states):
                if i >= len(visit.states):
                    return self._fail(out, f"could not {visit.stuck}")
                why, look = _same_state(old, visit.states[i])
                if look:
                    out.looks.append(look)
                if why:
                    walked = ", then ".join(map(str, walk))
                    return self._fail(out, f"after the checker did this: {walked}, {why}" if i else why)
        out.screen = ""
        out.bytes = round(sum(v.bytes for v in out.visits) / len(out.visits))
        return out

    @staticmethod
    def _fail(out: Verdict, reason: str) -> Verdict:
        out.ok, out.reason, out.bytes = False, reason, 0
        return out
