"""Miner for pages saved from the live web: pictures offered in several sizes, backgrounds, transparency.

The reference miner knows one tidy kind of page. This one takes the page as it is. It looks at every picture
where the page shows it, at many widths, and saves each file again at the lowest quality that still passes
at that size. Fonts keep the characters on the page and on a keyboard. Styles are only tidied, never cut:
a live page has scripts that may need a rule nothing uses yet.
"""

from __future__ import annotations

import html
import io
import multiprocessing
import re
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass

import numpy as np
from fontTools import subset
from PIL import Image

from .baseline import rename_refs, squeeze_css, squeeze_html
from .bundle import Bundle
from .judge import Judge, Verdict
from .look import MIN_TILE, Look, compare
from .miner import HEADROOM, QUALITIES, Margin, _open
from .probes import Screen, Step
from .render import BrowserHost

# Widths between the ones the judge can draw, so that every size a browser may pick is seen here first.
SCREENS = (
    *(Screen("phone", w, 800, 2, 0) for w in (320, 375, 430, 480)),
    *(Screen("tablet", w, 1000, d, 0) for w in (481, 600, 768, 900, 1000) for d in (1, 2)),
    *(Screen("desktop", w, 900, 1, 0) for w in (1001, 1200, 1440, 1680, 1920)),
)
MOVED = 0.02  # pixels. Many boxes, each a little taller, add up to a longer page
SPARE = 1.06  # a width between two of those can need slightly more pixels
STEP_UP = 2  # how many quality steps to add when the judge was not happy with a picture
# Browsers shrink fine patterns, such as woven cloth, in their own way, so aim well inside the limits.
CAREFUL = Margin(worst=0.85)
PICTURES_PER_BATCH = 90  # practise on three more draws for every so many pictures
WORTH_IT = 0.9  # only make a picture smaller if at least this much goes
Tries = dict[tuple, tuple[bytes, Look]]  # (size, quality) -> the file, and how close it looks
PICTURES = (".jpg", ".jpeg", ".png", ".webp", ".avif")
FONTS = (".woff2", ".woff", ".ttf", ".otf")

# Every picture on the page with the file the browser chose for it. Backgrounds count too.
SIGHTINGS = """() => {
  const out = [], path = u => { const l = new URL(u, document.baseURI); return l.pathname.slice(1); };
  const add = (e, u, fit) => {
    const b = e.getBoundingClientRect();
    out.push({src: path(u), x: b.x + scrollX, y: b.y + scrollY, w: b.width, h: b.height, fit});
  };
  for (const e of document.querySelectorAll('*')) {
    if (e.tagName === 'IMG' && e.currentSrc) add(e, e.currentSrc, getComputedStyle(e).objectFit);
    else if (e.tagName === 'image') add(e, e.href.baseVal, 'fixed');
    else if (e.tagName === 'VIDEO' && e.poster) add(e, e.poster, 'fixed');
    for (const part of [null, '::before', '::after']) {
      const s = getComputedStyle(e, part);
      for (const m of s.backgroundImage.matchAll(/url\\("([^"]+)"\\)/g))
        if (!m[1].startsWith('data:'))
          add(e, m[1], !part && ['cover', 'contain'].includes(s.backgroundSize) ? s.backgroundSize : 'fixed');
    }
  }
  return out;
}"""


@dataclass
class Need:
    """The most a file is asked for, over every screen: in device pixels, and in the pixels a person sees."""

    device: float = 0.0  # as a fraction of the file's own size
    seen: float = 0.0
    fixed: bool = False  # its own size matters to the page, so leave that alone


def _sightings(host: BrowserHost, bundle: Bundle) -> list[tuple[Screen, list[dict]]]:
    out = []
    for screen in SCREENS:
        context, page = _open(host, bundle, screen)
        out.append((screen, page.evaluate(SIGHTINGS)))
        context.close()
    return out


def _still(data: bytes) -> Image.Image | None:
    image = Image.open(io.BytesIO(data))
    if getattr(image, "n_frames", 1) > 1:
        return None
    return image.convert("RGBA" if image.has_transparency_data else "RGB")


def _size(size: tuple[int, int], need: Need) -> tuple[int, int]:
    scale = need.device * SPARE
    if need.fixed or scale >= WORTH_IT:
        return size
    return max(1, round(size[0] * scale)), max(1, round(size[1] * scale))


def _measure(host: BrowserHost, original: Bundle, pictures: dict[str, tuple[int, int]]) -> dict[str, Need]:
    before = _sightings(host, original)
    needs: dict[str, Need] = {}
    for screen, items in before:
        for i in items:
            if i["src"] not in pictures or not i["w"] or not i["h"]:
                continue
            (width, height), need = pictures[i["src"]], needs.setdefault(i["src"], Need())
            pick = min if i["fit"] in ("contain", "scale-down") else max
            scale = pick(i["w"] / width, i["h"] / height)
            need.seen = max(need.seen, scale)
            need.device = max(need.device, scale * screen.density)
            need.fixed |= i["fit"] in ("fixed", "none")

    # Try the new sizes with blank pictures first. If a box on the page moves, its picture keeps its size.
    trial = Bundle(original)
    for src, need in needs.items():
        size = _size(pictures[src], need)
        if size != pictures[src]:
            buf = io.BytesIO()
            Image.new("RGB", size).save(buf, "PNG")
            trial[src] = buf.getvalue()
    for (_, old), (_, new) in zip(before, _sightings(host, trial)):
        for a, b in zip(old, new):
            if a["src"] in needs and (abs(a["w"] - b["w"]) > MOVED or abs(a["h"] - b["h"]) > MOVED):
                needs[a["src"]].fixed = True
    return needs


def _views(image: Image.Image) -> np.ndarray:
    """The picture as a person sees it. A see-through one is judged on white and on black."""
    if image.mode != "RGBA":
        return np.asarray(image, dtype=np.float32)
    a = np.asarray(image, dtype=np.float32)
    ink, cover = a[..., :3], a[..., 3:] / 255
    return np.concatenate([ink * cover + 255 * (1 - cover), ink * cover])


def _lightest(src: str, data: bytes, need: Need, floor: int, known: Tries) -> tuple[str, int, bytes, Tries]:
    """Lowest quality that stays inside the margin at the largest size a person sees it, and never under ``floor``."""
    image = _still(data)
    size = _size(image.size, need)
    small = image.resize(size, Image.LANCZOS) if size != image.size else image
    seen = min(1.0, need.seen)
    shape = (max(8, round(image.width * seen)), max(8, round(image.height * seen)))
    target = _views(image.resize(shape, Image.BOX))

    def attempt(quality: int) -> tuple[bytes, Look]:
        key = (size, quality)
        if key not in known:
            buf = io.BytesIO()
            small.save(buf, "AVIF", quality=quality, speed=6, subsampling="4:2:0", max_threads=1)
            back = Image.open(io.BytesIO(buf.getvalue())).convert(image.mode).resize(shape, Image.BOX)
            known[key] = buf.getvalue(), compare(target, _views(back))
        return known[key]

    low, high = floor, len(QUALITIES) - 1
    while low < high:
        middle = (low + high) // 2
        look = attempt(QUALITIES[middle])[1]
        if look.worst >= CAREFUL.worst and look.mean >= CAREFUL.mean and look.tint <= CAREFUL.tint:
            high = middle
        else:
            low = middle + 1
    return src, low, attempt(QUALITIES[low])[0], known


def _slim_font(data: bytes, text: str) -> bytes:
    options = subset.Options(flavor="woff2", layout_features=["*"], hinting=False, notdef_outline=True)
    options.drop_tables += ["FFTM", "PROD"]  # editor notes, which the tool would warn about
    font = subset.load_font(io.BytesIO(data), options)
    tool = subset.Subsetter(options)
    tool.populate(text=text)
    tool.subset(font)
    buf = io.BytesIO()
    subset.save_font(font, buf, options)
    return buf.getvalue()


def _tidy(original: Bundle) -> tuple[Bundle, dict[str, str]]:
    """Fonts and text files. These do not depend on how the page looks, so they are done once."""
    words = "".join(d.decode("utf-8", "replace") for p, d in original.items() if p.endswith((".html", ".css", ".js")))
    words += html.unescape(words)  # &nbsp; and its kind
    words += re.sub(r"\\([0-9a-fA-F]{2,6})", lambda m: chr(min(int(m[1], 16), 0x10FFFF)), words)  # icons: \e900
    words += "".join(map(chr, range(32, 127)))
    words += "“”‘’‚„‹›«»…–—•\u00a0"  # a browser writes some of these itself, as around a <q>
    text = "".join(set(words + words.upper() + words.lower()))
    out, names = Bundle(original), {}
    for path, data in original.items():
        if path.endswith(FONTS):
            try:
                slim = _slim_font(data, text)
            except Exception:  # noqa: BLE001, S112  a font this tool cannot read stays as it is
                continue
            if len(slim) < len(data):
                names[path] = path.rsplit(".", 1)[0] + ".woff2"
                del out[path]
                out[names[path]] = slim
        elif path.endswith(".css"):
            out[path] = squeeze_css(data.decode()).encode()
        elif path.endswith(".html"):
            out[path] = squeeze_html(data.decode()).encode()
    return out, names


def _blame(host: BrowserHost, original: Bundle, at: tuple[int, int], screen: Screen, walk: list[Step]) -> set[str]:
    """The files shown where the judge saw the difference. Pictures can lie on top of each other."""
    x, y = at
    context, page = _open(host, original, screen)
    for step in walk:
        host.act(page, step)
    items = [i for i in page.evaluate(SIGHTINGS) if i["w"] and i["h"] and i["src"].endswith(PICTURES)]
    context.close()

    def distance(i: dict) -> float:
        return max(i["x"] - x - 8, 0, x - i["x"] - i["w"]) + max(i["y"] - y - 8, 0, y - i["y"] - i["h"])

    return {i["src"] for i in items if distance(i) == 0}


def _weak_spot(verdict: Verdict) -> int | None:
    """Index of the look that has to get better, or None if the trouble is not how the page looks."""
    if not verdict.ok:
        return len(verdict.looks) - 1 if verdict.looks and not verdict.looks[-1].ok else None
    return min(range(len(verdict.looks)), key=lambda i: verdict.looks[i].worst)


def _moment(judge: Judge, i: int) -> tuple[Screen, list[Step]]:
    """The screen of look number ``i``, and what had been pressed by then. Each visit has one look on arrival,
    and one after the walk unless the original itself could not be walked."""
    moments = []
    for screen, visit, walk in zip(judge.screens, judge.reference, judge.walks):
        moments += [(screen, []), (screen, walk)][: len(visit.states)]
    return moments[i]


def _batch(host: BrowserHost, original: Bundle, page_id: str, number: int) -> list[Judge]:
    return [Judge(host, original, f"practice-{3 * number + i}", page_id) for i in range(3)]


def mine(host: BrowserHost, original: Bundle, page_id: str, tries: int = 25, log=lambda _: None) -> Bundle | None:
    """Answer one page, or give up. Like the reference miner, it checks itself against draws it makes up."""
    pictures = {p: i.size for p, d in original.items() if p.endswith(PICTURES) and (i := _still(d))}
    needs = _measure(host, original, pictures)
    log(f"{page_id}: {len(needs)} of {len(pictures)} picture files are shown at some width")
    base, font_names = _tidy(original)
    # A long page gives a check more places to find something, so it gets more practice.
    practice = max(1, round(len(needs) / PICTURES_PER_BATCH))
    batch, judges = 0, _batch(host, original, page_id, 0)
    floors: dict[str, int] = dict.fromkeys(needs, 0)
    used: dict[str, int] = {}
    known: dict[str, Tries] = {src: {} for src in needs}
    blobs: dict[str, bytes] = {}
    todo = set(needs)

    # Separate processes, because most of the work is arithmetic on pictures. Spawned, because a browser is open.
    with ProcessPoolExecutor(mp_context=multiprocessing.get_context("spawn")) as pool:
        for turn in range(tries):
            jobs = [pool.submit(_lightest, src, original[src], needs[src], floors[src], known[src]) for src in todo]
            for job in jobs:
                src, used[src], blobs[src], known[src] = job.result()
            out, names = Bundle(base), dict(font_names)
            for src, blob in blobs.items():
                if len(blob) < len(original[src]):
                    names[src] = src.rsplit(".", 1)[0] + ".avif"
                    del out[src]
                    out[names[src]] = blob
            out = rename_refs(out, names)
            log(f"{page_id}: try {turn + 1}: {sum(map(len, out.values())):,} bytes in all files")
            todo, good = set(), True
            for judge in judges:  # learn from the whole batch before trying again
                verdict = judge.judge(out)
                if verdict.ok and verdict.worst >= MIN_TILE + HEADROOM:
                    continue
                good = False
                i = _weak_spot(verdict)
                log(f"{page_id}: {verdict.screen} {verdict.reason or 'too close to the limit'}")
                if i is None:
                    return None
                screen, walk = _moment(judge, i)
                todo |= _blame(host, original, verdict.looks[i].where, screen, walk) & needs.keys()
            if good:
                log(f"{page_id}: {verdict.bytes:,} bytes, practice batch {batch + 1} of {practice}")
                batch += 1
                if batch == practice:
                    return out
                judges = []  # let go of the old pictures first, they are large
                judges = _batch(host, original, page_id, batch)
                continue
            if not todo:
                return None  # not a matter of picture quality; this miner cannot fix it
            for src in list(todo):
                floors[src] = used[src] + STEP_UP
                if floors[src] >= len(QUALITIES):  # as good as this miner can make it, so send the original file
                    blobs[src] = original[src]
                    todo.remove(src)
    return None
