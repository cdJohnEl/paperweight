"""Open a bundle in a real browser, with no network, and write down what happens."""

from __future__ import annotations

import io
import os
import posixpath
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
STEP_TIMEOUT = 2500
LOAD_TIMEOUT = 15000

FACTS = """() => {
  const meta = {};
  for (const m of document.querySelectorAll('meta[name],meta[property]'))
    meta[m.getAttribute('name') || m.getAttribute('property')] = m.content;
  const canonical = document.querySelector('link[rel=canonical]');
  return {
    title: document.title,
    lang: document.documentElement.lang,
    meta,
    canonical: canonical ? canonical.getAttribute('href') : null,
    text: document.body.innerText.replace(/\\s+/g, ' ').trim(),
    links: [...document.links].map(a => [a.innerText.trim(), a.getAttribute('href')]),
    fields: [...document.querySelectorAll('input,select,textarea')].map(e =>
      [e.type, e.name, e.value, !!e.checked, e.required]),
  };
}"""

SETTLE = """async () => {
  const wait = ms => new Promise(r => setTimeout(r, ms));
  for (let y = 0; y < document.documentElement.scrollHeight; y += innerHeight * 0.8) {
    scrollTo(0, y); await wait(20);
  }
  await document.fonts.ready;
  await Promise.all([...document.images].map(i =>
    i.complete ? i.decode().catch(() => {}) : new Promise(r => { i.onload = i.onerror = r; })));
  scrollTo(0, 0);
  await wait(60);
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

    @property
    def bytes(self) -> int:
        return sum(self.fetched.values())


class BrowserHost:
    """One Chromium, reused for many visits. Each visit gets a clean context."""

    def __init__(self) -> None:
        # Pages come from strangers, so the sandbox stays on unless told otherwise.
        sandbox = os.environ.get("PAPERWEIGHT_NO_SANDBOX") != "1"
        self._pw = sync_playwright().start()
        self.browser: Browser = self._pw.chromium.launch(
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

    def visit(self, bundle: Bundle, screen: Screen, steps: list[Step] | None = None) -> Visit:
        """Load the page, look at it, use it, and look again.

        With ``steps=None`` the page's own controls are listed and the walk is
        drawn from them: that is how the original is visited. A submission is then
        given the original's steps.
        """
        seen = Visit(screen)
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
                route.abort()

        try:
            context.route("**/*", serve)
            page = context.new_page()
            page.set_default_timeout(STEP_TIMEOUT)
            page.on("dialog", lambda d: d.dismiss())
            page.goto(ORIGIN + "/", wait_until="load", timeout=LOAD_TIMEOUT)
            page.evaluate(SETTLE)
            seen.states.append(self._look(page))
            if steps is None:
                seen.controls = self._controls(page)
                steps = screen.steps(seen.controls)
            for step in steps:
                try:
                    self.act(page, step)
                except Error:
                    seen.stuck = step
                    return seen
            if steps:
                page.evaluate(SETTLE)
                seen.states.append(self._look(page))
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
    def _look(page: Page) -> State:
        raw = page.screenshot(full_page=True, animations="disabled", caret="hide", type="png")
        shot = Image.open(io.BytesIO(raw)).convert("RGB")
        density = round(page.evaluate("devicePixelRatio"))
        return State(
            facts=page.evaluate(FACTS),
            aria=page.locator("body").aria_snapshot(),
            pixels=to_css_pixels(shot, density),
            shot=shot,
        )
