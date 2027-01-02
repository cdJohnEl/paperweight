"""Open a bundle in a real browser, with no network, and write down what happens."""

from __future__ import annotations

import io
import json
import os
import posixpath
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from urllib.parse import unquote, urlsplit

import numpy as np
from PIL import Image
from playwright.sync_api import Browser, Error, Page, sync_playwright

from .bundle import TYPES, Bundle, wire_size
from .look import to_css_pixels
from .probes import Control, Screen, Step

ORIGIN = "https://page.test"
ROLES = ("button", "tab", "checkbox", "radio", "textbox", "combobox")

# Milliseconds for any one thing the browser does with a page. The original gets as long as a slow computer
# may need. A submission gets a limit set by how long the original took on the same computer: see `Visit.limit`.
PATIENT = 60_000
STEP_TIMEOUT = 2500
LOAD_TIMEOUT = 15_000
SLACK = 3

# A form that is sent empty makes the browser itself put up a bubble, which fades when it likes. The page
# still learns that the form is not complete.
NO_BUBBLES = "addEventListener('invalid', e => e.preventDefault(), true)"

FACTS = """() => {
  const meta = {};
  for (const m of document.querySelectorAll('meta[name],meta[property]'))
    meta[m.getAttribute('name') || m.getAttribute('property')] = m.content;
  const canonical = document.querySelector('link[rel=canonical]');
  return JSON.stringify({
    title: document.title,
    lang: document.documentElement.lang,
    meta,
    canonical: canonical ? canonical.getAttribute('href') : null,
    text: document.body.innerText.replace(/\\s+/g, ' ').trim(),
    links: [...document.links].map(a => [a.innerText.replace(/\\s+/g, ' ').trim(), a.getAttribute('href')]),
    fields: [...document.querySelectorAll('input,select,textarea')].map(e =>
      [e.type, e.name, e.value, !!e.checked, e.required]),
  });
}"""

# Run with wait_for_function, which stops waiting for a page that hangs. evaluate would wait for ever.
SETTLE = """async () => {
  const wait = ms => new Promise(r => setTimeout(r, ms));
  for (let y = 0; y < document.documentElement.scrollHeight; y += innerHeight * 0.8) {
    scrollTo({top: y, behavior: 'instant'}); await wait(20);  // some pages ask for smooth scrolling, which takes time
  }
  await document.fonts.ready;
  await Promise.all([...document.images].map(i =>
    i.complete ? i.decode().catch(() => {}) : new Promise(r => { i.onload = i.onerror = r; })));
  scrollTo({top: 0, behavior: 'instant'});
  await wait(60);
  return true;
}"""


@dataclass
class State:
    """What a visitor has in front of them at one moment."""

    facts: dict
    aria: str
    pixels: np.ndarray
    shot: Image.Image


@dataclass
class Visit:
    screen: Screen
    states: list[State] = field(default_factory=list)  # on arrival, then after the walk
    fetched: dict[str, int] = field(default_factory=dict)  # path -> bytes on the wire
    strays: list[str] = field(default_factory=list)  # requests outside the bundle
    controls: list[Control] = field(default_factory=list)
    stuck: Step | None = None
    slowest: float = 0.0  # milliseconds, the longest any one thing took

    @property
    def limit(self) -> float:
        """How long a submission may take over one thing, if this was the visit to the original."""
        return min(PATIENT, max(STEP_TIMEOUT, SLACK * self.slowest))

    @property
    def bytes(self) -> int:
        return sum(self.fetched.values())


class BrowserHost:
    """One Chromium, reused for many visits. Each visit gets a clean context."""

    def __init__(self) -> None:
        self._pw = sync_playwright().start()
        self.browser: Browser = self._launch()

    def _launch(self) -> Browser:
        # Pages come from strangers, so the sandbox stays on unless told otherwise.
        sandbox = os.environ.get("PAPERWEIGHT_NO_SANDBOX") != "1"
        return self._pw.chromium.launch(
            chromium_sandbox=sandbox,
            executable_path=os.environ.get("PAPERWEIGHT_CHROMIUM") or None,
            args=[
                "--disable-blink-features=AutomationControlled",
                "--font-render-hinting=none",
                "--disable-lcd-text",
                "--force-color-profile=srgb",
            ],
        )

    def close(self) -> None:
        self.browser.close()
        self._pw.stop()

    def __enter__(self) -> BrowserHost:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def visit(self, bundle: Bundle, screen: Screen, steps: list[Step] | None = None, limit: float = PATIENT) -> Visit:
        """Load the page, look at it, use it, and look again.

        With ``steps=None`` the page's own controls are listed and the walk is
        drawn from them: that is how the original is visited. A submission is then
        given the original's steps, and the original's ``limit``.
        """
        if not self.browser.is_connected():  # an earlier page may have brought it down
            self.browser = self._launch()
        seen = Visit(screen)

        def timed(do: Callable, *args, **kwargs):
            start = time.monotonic()
            result = do(*args, **kwargs)
            seen.slowest = max(seen.slowest, (time.monotonic() - start) * 1000)
            return result

        context = self.browser.new_context(
            viewport={"width": screen.width, "height": screen.height},
            device_scale_factor=screen.density,
            is_mobile=screen.name == "phone",
            has_touch=screen.name != "desktop",
            reduced_motion="reduce",
            service_workers="block",
            locale="en-GB",
            timezone_id="UTC",
        )

        def serve(route) -> None:
            url = urlsplit(route.request.url)
            path = unquote(url.path).lstrip("/") or "index.html"
            if f"{url.scheme}://{url.netloc}" == ORIGIN and path in bundle:
                data = bundle[path]
                seen.fetched[path] = wire_size(path, data)
                kind = TYPES[posixpath.splitext(path)[1].lower()]
                route.fulfill(status=200, body=data, content_type=kind)
            elif path == "favicon.ico":
                route.fulfill(status=404, body="")
            else:
                seen.strays.append(route.request.url[:200])
                if route.request.is_navigation_request():
                    route.fulfill(status=204)  # a form sent elsewhere: "no content" leaves the visitor on the page
                else:
                    route.abort()

        try:
            context.route("**/*", serve)
            context.add_init_script(NO_BUBBLES)
            page = context.new_page()
            page.set_default_timeout(limit)
            page.on("dialog", lambda d: d.dismiss())
            timed(page.goto, ORIGIN + "/", wait_until="load", timeout=max(limit, LOAD_TIMEOUT))
            timed(page.wait_for_function, SETTLE)
            seen.states.append(self._look(page, screen, timed))
            if steps is None:
                seen.controls = self._controls(page)
                steps = screen.steps(seen.controls)
                page.set_default_timeout(seen.limit)  # some controls can never be pressed, so do not wait long
            for step in steps:
                try:
                    timed(self.act, page, step)
                except Error:
                    seen.stuck = step
                    return seen
            if steps:
                page.set_default_timeout(limit)
                timed(page.wait_for_function, SETTLE)
                seen.states.append(self._look(page, screen, timed))
        finally:
            context.close()
        return seen

    @staticmethod
    def _controls(page: Page) -> list[Control]:
        found: list[Control] = []
        for role in ROLES:
            counts: dict[str, int] = {}
            for handle in page.get_by_role(role).all():
                line = handle.aria_snapshot().splitlines()[0]
                name = line.split('"')[1] if line.count('"') >= 2 else ""
                if not name:
                    continue
                found.append(Control(role, name, counts.get(name, 0)))
                counts[name] = counts.get(name, 0) + 1
        for i, handle in enumerate(page.locator("summary").all()):
            if handle.is_visible():
                found.append(Control("summary", handle.inner_text().strip(), 0))
        return found

    @staticmethod
    def act(page: Page, step: Step) -> None:
        c = step.control
        if c.role == "summary":
            target = page.locator("summary").filter(has_text=c.name).first
        else:
            target = page.get_by_role(c.role, name=c.name, exact=True).nth(c.nth)
        if step.text is None:
            target.click()
        else:
            target.fill(step.text)

    @staticmethod
    def _look(page: Page, screen: Screen, timed: Callable) -> State:
        raw = timed(page.screenshot, full_page=True, animations="disabled", caret="hide", type="png")
        shot = Image.open(io.BytesIO(raw)).convert("RGB")
        return State(
            facts=json.loads(timed(page.wait_for_function, FACTS).json_value()),
            aria=timed(page.locator("body").aria_snapshot),
            pixels=to_css_pixels(shot, round(screen.density)),
            shot=shot,
        )
