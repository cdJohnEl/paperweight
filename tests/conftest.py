import io

import numpy as np
import pytest
from PIL import Image, ImageFilter

from paperweight.bundle import Bundle
from paperweight.judge import Judge
from paperweight.render import BrowserHost

HTML = """<!DOCTYPE html>
<html lang="en"><head><title>Stall</title><meta name="viewport" content="width=device-width">
<!-- a comment that costs bytes --><link rel="stylesheet" href="a.css"></head>
<body><h1>Stall</h1><img src="p.png" alt="A soft pattern"><p>Three left at 4,500.</p>
<a href="/more">More</a> <button type="button" id="b">Reserve</button> <span id="n">0</span>
<label>Name <input type="text"></label>
<script src="a.js"></script></body></html>"""
CSS = """/* styles */ body { font-family: sans-serif; margin: 20px }
img { width: 100%; display: block; height: 260px; object-fit: cover }  .never { color: red }"""
JS = """// count reservations
var n = 0;
document.getElementById("b").addEventListener("click", function () {
  n = n + 1;
  document.getElementById("n").textContent = n;
});
"""


@pytest.fixture(scope="session")
def host():
    with BrowserHost() as h:
        yield h


@pytest.fixture(scope="session")
def page():
    noise = np.random.default_rng(7).integers(0, 255, (45, 60, 3), dtype=np.uint8)
    image = Image.fromarray(noise).resize((900, 675), Image.BICUBIC).filter(ImageFilter.GaussianBlur(3))
    buf = io.BytesIO()
    image.save(buf, "PNG")
    return Bundle({"index.html": HTML.encode(), "a.css": CSS.encode(), "a.js": JS.encode(), "p.png": buf.getvalue()})


@pytest.fixture(scope="session")
def judge(host, page):
    return Judge(host, page, "0xfeed", "stall")
