"""Reference miner: looks at how the page is really used, then cuts to fit.

It is meant to be beaten. It never rewrites JavaScript, which is where most of
the remaining weight sits once the images are done.
"""

from __future__ import annotations

import io
import re
from dataclasses import dataclass

import numpy as np
import tinycss2
from fontTools import subset
from PIL import Image

from .baseline import rename_refs, squeeze_css, squeeze_html
from .bundle import Bundle
from .judge import Judge, Verdict
from .look import MIN_TILE, Look, compare
from .probes import Screen, Step
from .render import ORIGIN, BrowserHost

HEADROOM = 0.04  # a new draw can be this much harsher than the practice ones
QUALITIES = (24, 30, 36, 42, 48, 54, 60, 66, 72, 80)

# The widest each kind of screen can be, at the highest density the checks use.
PHONE = Screen("phone", 480, 900, 2, 0)
LARGE = (Screen("tablet", 1000, 1200, 2, 0), Screen("desktop", 1920, 1000, 1, 0))
MAX_SPARE = 2.5  # past this a separate phone copy is not worth having
PHONE_COPY = "@phone"  # marks the smaller copy of an image
PHONE_MEDIA = "(max-width: 480px)"

MEASURE = """() => [...document.images].map(i => {
  const b = i.getBoundingClientRect(), s = getComputedStyle(i);
  return {src: i.getAttribute('src'), x: b.x, y: b.y + scrollY, w: b.width, h: b.height, fit: s.objectFit};
})"""


MATCHES = "s => { try { return !!document.querySelector(s) } catch { return true } }"


@dataclass(frozen=True)
class Margin:
    """How far inside the judge's limits to aim. Raised when a self-check fails."""

    worst: float = 0.75
    mean: float = 0.988
    tint: float = 6.0
    spare: float = 1.0  # extra pixels, because browsers shrink fine texture their own way

    def tighter(self) -> Margin:
        return Margin(min(0.97, self.worst + 0.04), min(0.998, self.mean + 0.002), self.tint - 0.4, self.spare * 1.3)


def _open(host: BrowserHost, bundle: Bundle, screen: Screen):
    context = host.browser.new_context(
        viewport={"width": screen.width, "height": screen.height},
        device_scale_factor=screen.density,
        is_mobile=screen.name == "phone",
    )

    def serve(route):
        path = route.request.url.removeprefix(ORIGIN).lstrip("/") or "index.html"
        if path in bundle:
            route.fulfill(body=bundle[path], content_type="text/html" if path == "index.html" else None)
        else:
            route.abort()

    context.route("**/*", serve)
    page = context.new_page()
    page.goto(ORIGIN + "/", wait_until="load")
    return context, page


def _needed(host: BrowserHost, bundle: Bundle) -> tuple[dict[str, dict], dict[str, dict]]:
    """Displayed size of every image on a phone and on larger screens, in device pixels."""

    def grow(into: dict, screen: Screen, items: list[dict]) -> None:
        for item in items:
            w, h = item["w"] * screen.density, item["h"] * screen.density
            old = into.setdefault(item["src"], {"w": 0.0, "h": 0.0, "density": 1, "fit": item["fit"]})
            if w > old["w"]:
                old["density"] = screen.density  # judged after shrinking by this much
            old["w"], old["h"] = max(old["w"], w), max(old["h"], h)

    small, large = {}, {}
    context, page = _open(host, bundle, PHONE)
    grow(small, PHONE, page.evaluate(MEASURE))
    context.close()
    for screen in LARGE:
        context, page = _open(host, bundle, screen)
        grow(large, screen, page.evaluate(MEASURE))
        context.close()
    return small, large


def _fit(image: Image.Image, need: dict, spare: float) -> Image.Image:
    """Smallest size that still fills its box with real pixels."""
    pick = min if need["fit"] == "contain" else max
    scale = spare * pick(need["w"] / image.width, need["h"] / image.height)
    if scale >= 1 or scale <= 0:
        return image
    return image.resize((round(image.width * scale), round(image.height * scale)), Image.LANCZOS)


class Encoder:
    """AVIF encodes and how they measured, kept so a retry only does new work."""

    def __init__(self) -> None:
        self._done: dict[tuple, tuple[bytes, Look]] = {}

    def _try(self, key: str, image: Image.Image, density: int, quality: int) -> tuple[bytes, Look]:
        memo = (key, image.size, quality)
        if memo not in self._done:
            buf = io.BytesIO()
            image.save(buf, "AVIF", quality=quality, speed=6, subsampling="4:2:0")
            back = Image.open(io.BytesIO(buf.getvalue())).convert("RGB")
            look = compare(self._seen(image, density), self._seen(back, density))
            self._done[memo] = buf.getvalue(), look
        return self._done[memo]

    @staticmethod
    def _seen(image: Image.Image, density: int) -> np.ndarray:
        return np.asarray(image.reduce(density) if density > 1 else image, dtype=np.float32)

    def lightest(self, key: str, image: Image.Image, density: int, margin: Margin) -> bytes:
        """Lowest quality that stays inside the margin when seen at normal size."""
        blob = b""
        for quality in QUALITIES:
            blob, look = self._try(key, image, density, quality)
            if look.worst >= margin.worst and look.mean >= margin.mean and look.tint <= margin.tint:
                break
        return blob


def _drop_unused_css(host: BrowserHost, bundle: Bundle) -> Bundle:
    """Keep a rule if anything on the page matches it, ignoring states such as :hover."""
    words = set(
        re.findall(
            r"[\w-]+",
            " ".join(
                bundle[p].decode()
                for p in bundle
                if p.endswith((".html",)) or (p.endswith(".js") and "vendor" not in p)
            ),
        )
    )
    context, page = _open(host, bundle, PHONE)

    def used(selector: str) -> bool:
        if any(c not in words for c in re.findall(r"\.([\w-]+)", selector)):
            return False
        # Classes and attributes may be set later by a script, so ask only about the elements.
        bare = re.sub(r"\.[\w-]+|\[[^\]]*\]", "", _plain(selector))
        bare = re.sub(r"(^|[\s>+~])(?=[>+~]|$)", r"\1*", bare)
        return page.evaluate(MATCHES, bare)

    def walk(rules) -> str:
        out = []
        for rule in rules:
            if rule.type == "qualified-rule":
                keep = [s for s in tinycss2.serialize(rule.prelude).split(",") if "(" in s or ")" in s or used(s)]
                if keep:
                    out.append(",".join(keep) + "{" + tinycss2.serialize(rule.content) + "}")
            elif rule.type == "at-rule" and rule.at_keyword in ("media", "supports") and rule.content:
                inner = walk(tinycss2.parse_rule_list(rule.content, True, True))
                if inner:
                    out.append(f"@{rule.at_keyword}{tinycss2.serialize(rule.prelude)}{{{inner}}}")
            elif rule.type == "at-rule" and rule.at_keyword.endswith("keyframes"):
                continue
            elif rule.type == "at-rule":
                out.append(rule.serialize())
        return "".join(out)

    out = Bundle(bundle)
    for path in bundle:
        if path.endswith(".css"):
            css = walk(tinycss2.parse_stylesheet(bundle[path].decode(), True, True))
            css = _drop_unused_variables(css)
            out[path] = squeeze_css(css).encode()
    context.close()
    return out


def _plain(selector: str) -> str:
    return re.sub(r"::?[\w-]+(\([^)]*\))?", "", selector).strip() or "*"


def _drop_unused_variables(css: str) -> str:
    while True:
        used = set(re.findall(r"var\((--[\w-]+)", css))
        slim = re.sub(r"(--[\w-]+)\s*:[^;{}]*(;|(?=\}))", lambda m, used=used: m[0] if m[1] in used else "", css)
        if slim == css:
            return css
        css = slim


def _inline_css(bundle: Bundle) -> Bundle:
    """Put stylesheets in the page: one request fewer each, and they compress together."""
    out = Bundle(bundle)
    html = out["index.html"].decode()

    def swap(match: re.Match) -> str:
        path = match[1]
        css = out.pop(path).decode()
        base = path.rsplit("/", 1)[0] + "/" if "/" in path else ""
        return "<style>" + re.sub(r'url\("?(?!data:)([^")]+)"?\)', rf"url({base}\1)", css) + "</style>"

    html = re.sub(r'<link rel="stylesheet" href="([^"]+)">', swap, html)
    out["index.html"] = html.replace("</style>\n<style>", "").encode()
    return out


def _subset_fonts(bundle: Bundle) -> Bundle:
    """Keep only the characters this page can show, scripts included."""
    text = "".join(bundle[p].decode() for p in bundle if p == "index.html" or (p.endswith(".js") and "vendor" not in p))
    text += "".join(map(chr, range(32, 127)))  # visitors can type anything on a keyboard
    out = Bundle(bundle)
    for path in bundle:
        if path.endswith(".woff2"):
            options = subset.Options(flavor="woff2", layout_features=["*"], hinting=False)
            font = subset.load_font(io.BytesIO(bundle[path]), options)
            tool = subset.Subsetter(options)
            tool.populate(text=text)
            tool.subset(font)
            buf = io.BytesIO()
            subset.save_font(font, buf, options)
            out[path] = min(buf.getvalue(), bundle[path], key=len)
    return out


def lighten(
    host: BrowserHost,
    original: Bundle,
    margins: dict[str, Margin] | None = None,
    encoder: Encoder | None = None,
) -> Bundle:
    """One attempt, not yet checked. ``margins`` overrides the default per image."""
    margins, encoder = margins or {}, encoder or Encoder()
    small, large = _needed(host, original)
    out = Bundle(original)
    html = squeeze_html(out["index.html"].decode())
    names: dict[str, str] = {}
    for src, need in large.items():
        if src not in out:
            continue
        image = Image.open(io.BytesIO(out.pop(src))).convert("RGB")
        stem = src.rsplit(".", 1)[0]
        margin = margins.get(src, Margin())
        big = encoder.lightest(src, _fit(image, need, margin.spare), need["density"], margin)
        tiny_need = small.get(src)
        out[f"{stem}.avif"] = big
        names[src] = f"{stem}.avif"
        close = margins.get(src + PHONE_COPY, Margin())
        if tiny_need and tiny_need["w"] and close.spare < MAX_SPARE:
            tiny = encoder.lightest(src + PHONE_COPY, _fit(image, tiny_need, close.spare), 2, close)
            if len(tiny) < 0.85 * len(big):
                out[f"{stem}-s.avif"] = tiny
                html = re.sub(
                    rf'<img src="{re.escape(src)}"',
                    f'<img src="{src}" srcset="{stem}-s.avif 4w, {src} 9999w" sizes="{PHONE_MEDIA} 1px, 9999px"',
                    html,
                )
    out["index.html"] = html.encode()
    out = rename_refs(out, names)
    out = _drop_unused_css(host, out)
    out = _subset_fonts(out)
    return _inline_css(out)


def _blame(host: BrowserHost, original: Bundle, verdict: Verdict, screen: Screen, walk: list[Step]) -> str | None:
    """Which image, and which copy of it, sits where the judge saw a difference?"""
    if not verdict.looks or (not verdict.ok and verdict.looks[-1].ok):
        return None
    x, y = verdict.looks[-1].where
    context, page = _open(host, original, screen)
    for step in walk:  # using the page can move its images
        host.act(page, step)
    images = page.evaluate(MEASURE)
    context.close()

    def distance(i: dict) -> float:
        dx = max(i["x"] - x, 0, x - i["x"] - i["w"])
        dy = max(i["y"] - y, 0, y - i["y"] - i["h"])
        return dx + dy

    if not images:
        return None
    return min(images, key=distance)["src"] + (PHONE_COPY if screen.name == "phone" else "")


def mine(host: BrowserHost, original: Bundle, page_id: str, tries: int = 20, log=lambda _: None) -> Bundle | None:
    """Answer one page, or give up. Checks itself against draws it makes up,
    because the real one does not exist yet, and spends more only where it has to."""
    judges = [Judge(host, original, f"practice-{i}", page_id) for i in range(3)]
    margins: dict[str, Margin] = {}
    encoder = Encoder()
    for _ in range(tries):
        answer = lighten(host, original, margins, encoder)
        for judge in judges:
            verdict = judge.judge(answer)
            if not verdict.ok or verdict.worst < MIN_TILE + HEADROOM:
                break
        else:
            log(f"{page_id}: {verdict.bytes:,} bytes")
            return answer
        # Two looks per screen, on arrival and after the walk. A failure is always the last one.
        i = len(verdict.looks) - 1
        if verdict.ok:  # passed, but too close to be sure of the next draw
            i = min(range(len(verdict.looks)), key=lambda i: verdict.looks[i].worst)
            verdict.looks = [verdict.looks[i]]
        screen = judge.screens[max(i, 0) // 2]
        log(f"{page_id}: {screen.name}: {verdict.reason or 'too close to the limit'}")
        image = _blame(host, original, verdict, screen, judge.walks[i // 2] if i % 2 else [])
        if image is None:
            return None  # not a matter of quality; this miner cannot fix it
        margins[image] = margins.get(image, Margin()).tighter()
    return None
