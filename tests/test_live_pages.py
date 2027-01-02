"""Things that only turned up on real shops' pages."""

import io

import numpy as np
from fontTools.ttLib import TTFont
from PIL import Image

from paperweight import shopminer
from paperweight.bundle import Bundle
from paperweight.judge import Judge
from paperweight.look import compare
from paperweight.shopminer import Need

SMOOTH = """<!DOCTYPE html><html lang="en" style="scroll-behavior:smooth"><title>Long</title>
<body style="margin:0"><header style="position:sticky;top:0;background:#123;height:60px"></header>
<div style="height:6000px;background:linear-gradient(red,blue)"></div>
<form><input type="email" required aria-label="Email"><button>Join</button></form></body></html>"""


def test_smooth_scrolling_and_form_warnings_do_not_change_the_verdict(host):
    page = Bundle({"index.html": SMOOTH.encode()})
    judge = Judge(host, page, "0xfeed", "long")
    top = judge.reference[2].states[0].pixels[:60].reshape(-1, 3)
    assert np.allclose(top, (0x11, 0x22, 0x33))  # back at the top, so the sticky bar is there
    for before, after in zip(judge.reference[2].states, judge.reference[2].states[1:]):
        assert np.abs(before.pixels[1000:5000] - after.pixels[1000:5000]).max() < 2  # no bubble over the page
    assert judge.judge(page).worst == 1


def test_a_form_sent_to_a_server_leaves_the_visitor_on_the_page(host):
    page = Bundle(
        {"index.html": b"<html><title>Shop</title><form action=/cart method=post><button>Add</button></form>"}
    )
    judge = Judge(host, page, "0xfeed", "cart")
    for visit in judge.reference:
        assert visit.strays == ["https://page.test/cart"]
        assert visit.states[1].facts["title"] == "Shop"
    assert judge.judge(page).ok


def test_spacing_inside_a_hidden_link_does_not_count(host):
    html = b"<html><title>Shop</title><p>Hi</p><div hidden><a href=/cart>Cart\n  \n  <b>0</b></a></div></html>"
    judge = Judge(host, Bundle({"index.html": html}), "0xfeed", "link")
    assert judge.judge(Bundle({"index.html": html.replace(b"\n  \n  ", b"\n")})).ok


def _picture(mode: str) -> bytes:
    noise = np.random.default_rng(3).integers(0, 255, (30, 40, len(mode)), dtype=np.uint8)
    buf = io.BytesIO()
    Image.fromarray(noise, mode).resize((800, 600), Image.BICUBIC).save(buf, "PNG")
    return buf.getvalue()


def test_a_see_through_picture_stays_see_through():
    data = _picture("RGBA")
    _, _, light, known = shopminer._lightest("a.png", data, Need(device=1, seen=0.5), 0, {})
    old, new = Image.open(io.BytesIO(data)), Image.open(io.BytesIO(light))
    assert new.size == old.size and new.mode == "RGBA" and len(light) < len(data) / 4
    views = [shopminer._views(i.resize((400, 300), Image.BOX)) for i in (old, new)]
    assert compare(*views).worst >= shopminer.CAREFUL.worst
    assert known  # kept, so a second try does not start again


def test_a_picture_shrinks_to_what_is_shown_unless_its_size_matters():
    data = _picture("RGB")
    small = shopminer._lightest("a.png", data, Need(device=0.5, seen=0.5), 0, {})[2]
    assert Image.open(io.BytesIO(small)).size == (424, 318)
    same = shopminer._lightest("a.png", data, Need(device=0.5, seen=0.5, fixed=True), 0, {})[2]
    assert Image.open(io.BytesIO(same)).size == (800, 600)


def test_a_font_keeps_marks_the_browser_writes_itself():
    path = next(p for p in Bundle.from_dir("pages/second-shelf") if p.endswith(".woff2"))
    font = Bundle.from_dir("pages/second-shelf")[path]
    page = Bundle({"index.html": b"<q>Hello</q>&eacute;", "f.woff2": font})
    slim = TTFont(io.BytesIO(shopminer._tidy(page)[0]["f.woff2"])).getBestCmap()
    whole = TTFont(io.BytesIO(font)).getBestCmap()
    assert {ord(c) for c in "“”é~"} & whole.keys() <= slim.keys()
