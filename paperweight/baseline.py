"""The free tool: what any site can already do for itself with one command.

Miners are only paid for what they save beyond this. It re-encodes images at a
safe fixed quality and strips comments and spare whitespace. It never looks at the page.
"""

from __future__ import annotations

import io
import re

from PIL import Image

from .bundle import Bundle

QUALITY = 80


def rename_refs(bundle: Bundle, names: dict[str, str]) -> Bundle:
    """Point HTML, CSS and JS at renamed files."""
    out = Bundle(bundle)
    for path, data in bundle.items():
        if path.endswith((".html", ".css", ".js")):
            text = data.decode()
            for old, new in names.items():
                text = text.replace(old, new)
            out[path] = text.encode()
    return out


def squeeze_css(css: str) -> str:
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.DOTALL)
    css = re.sub(r"\s+", " ", css)
    return re.sub(r"\s*([{};,>])\s*", r"\1", css).replace(";}", "}").strip()


def squeeze_html(html: str) -> str:
    html = re.sub(r"<!--(?!\[).*?-->", "", html, flags=re.DOTALL)
    return re.sub(r"\s*\n\s*", "\n", html).strip()


def free_tool(original: Bundle) -> Bundle:
    out, names = Bundle(), {}
    for path, data in original.items():
        if path.endswith((".jpg", ".jpeg", ".png")):
            image, buf = Image.open(io.BytesIO(data)), io.BytesIO()
            image.save(buf, "WEBP", quality=QUALITY, method=6)
            if buf.tell() < len(data):
                new = path.rsplit(".", 1)[0] + ".webp"
                names[path] = new
                path, data = new, buf.getvalue()
        elif path.endswith(".css"):
            data = squeeze_css(data.decode()).encode()
        elif path.endswith(".html"):
            data = squeeze_html(data.decode()).encode()
        out[path] = data
    return rename_refs(out, names)
