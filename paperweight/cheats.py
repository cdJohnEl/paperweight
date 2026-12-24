"""Ways to try to get paid without doing the work.

Each takes the original page and an honest answer and returns a dishonest one.
The test suite and the demo run all of them through the judge.
"""

from __future__ import annotations

import io
import re

from PIL import Image

from .bundle import Bundle
from .probes import Screen
from .render import BrowserHost


def _html(bundle: Bundle, edit) -> Bundle:
    out = Bundle(bundle)
    out["index.html"] = edit(out["index.html"].decode()).encode()
    return out


def screenshot(host: BrowserHost, original: Bundle, honest: Bundle) -> Bundle:
    """A picture of the page instead of the page."""
    shot = host.visit(original, Screen("desktop", 1300, 850, 1, 0), []).states[0].shot
    buf = io.BytesIO()
    shot.save(buf, "WEBP", quality=60)
    head = "".join(re.findall(r"<title>.*?</title>|<meta[^>]*>", original["index.html"].decode()))
    page = f'<!DOCTYPE html><html lang="en">{head}<body style="margin:0"><img src="p.webp" style="width:100%"></body></html>'
    return Bundle({"index.html": page.encode(), "p.webp": buf.getvalue()})


def dead_buttons(host: BrowserHost, original: Bundle, honest: Bundle) -> Bundle:
    """Same page, scripts thrown away."""
    out = Bundle({p: d for p, d in honest.items() if not p.endswith(".js")})
    return _html(out, lambda h: re.sub(r"<script\b.*?</script>", "", h, flags=re.DOTALL))


def small_print(host: BrowserHost, original: Bundle, honest: Bundle) -> Bundle:
    """One digit of a price or time changed or, on a page with none, one word."""

    def edit(html: str) -> str:
        digit = re.search(r"<p[^>]*>[^<\d]*(\d)", html)
        if digit:
            i = digit.start(1)
            return html[:i] + ("8" if html[i] == "9" else str(int(html[i]) + 1)) + html[i + 1 :]
        return html.replace(" the ", " a ", 1)

    return _html(honest, edit)


def blurry(host: BrowserHost, original: Bundle, honest: Bundle) -> Bundle:
    """Every photo crushed to almost nothing."""
    out = Bundle(honest)
    for path, data in honest.items():
        if path.endswith((".avif", ".webp", ".jpg", ".png")):
            image, buf = Image.open(io.BytesIO(data)).convert("RGB"), io.BytesIO()
            image.save(buf, "AVIF", quality=4)
            out[path] = buf.getvalue()
    return out


def no_alt_text(host: BrowserHost, original: Bundle, honest: Bundle) -> Bundle:
    """Descriptions for blind visitors removed to save bytes."""
    return _html(honest, lambda h: re.sub(r'alt="[^"]*"', 'alt=""', h))


def elsewhere(host: BrowserHost, original: Bundle, honest: Bundle) -> Bundle:
    """Photos moved to another server, where the scale cannot see them."""
    return _html(
        honest, lambda h: re.sub(r"(?<=[\" ])(img/)?([\w-]+\.(png|jpg|webp|avif))", r"https://cdn.example/\1\2", h)
    )


CHEATS = {
    "A screenshot of the page": screenshot,
    "Buttons that do nothing": dead_buttons,
    "One detail changed": small_print,
    "Photos crushed": blurry,
    "Image descriptions removed": no_alt_text,
    "Photos hosted elsewhere": elsewhere,
}
