"""Save a public web page as a bundle the judge can open with no network.

    python tools/freeze.py https://shop.example /tmp/shop

The page is opened once, as a visitor would, and written down as it then stands. Scripts are left out, so
what is saved is the page a visitor sees on arrival, not its menus or its basket. Everything else it can
show at any screen width is kept: pictures at each size it offers, styles and fonts.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import re
from urllib.parse import urljoin, urlsplit

from playwright.sync_api import Error, sync_playwright

from paperweight.bundle import Bundle

KINDS = {
    "text/css": ".css",
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/avif": ".avif",
    "image/gif": ".gif",
    "image/svg+xml": ".svg",
    "font/woff2": ".woff2",
    "font/woff": ".woff",
    "application/font-woff2": ".woff2",
    "application/font-woff": ".woff",
    "font/ttf": ".ttf",
    "font/otf": ".otf",
}
WIDTHS = (360, 540, 750, 1080, 1500, 2000)  # of the sizes a picture is offered in, keep the nearest to these
# What Chrome says it can read. Shops send smaller formats to browsers that ask for them.
ACCEPT = "image/avif,image/webp,image/apng,image/svg+xml,image/*,*/*;q=0.8"
CSS_URL = re.compile(r"""url\(\s*(["']?)(?!data:|#)([^"')]+)\1\s*\)|@import\s+(["'])([^"']+)\3""")

SCROLL = """async () => {
  const wait = ms => new Promise(r => setTimeout(r, ms));
  for (let y = 0; y < document.documentElement.scrollHeight && y < 30000; y += innerHeight * .7) {
    scrollTo(0, y); await wait(250);
  }
  scrollTo(0, 0); await wait(800);
}"""

# Everything that only works with scripts goes, and so do pop-ups, which would hide the page for ever.
CLEAN = """(widths) => {
  const drop = s => document.querySelectorAll(s).forEach(e => e.remove());
  for (const e of [...document.body.querySelectorAll('*')]) {
    const s = getComputedStyle(e), b = e.getBoundingClientRect();
    if (s.position === 'fixed' && b.width * b.height > .15 * innerWidth * innerHeight) e.remove();
  }
  drop('script,noscript,iframe,template,object,embed,link:not([rel~=stylesheet]):not([rel=canonical]),meta[http-equiv],base');
  const near = list => {
    const c = list.split(/,\\s+/).map(x => x.trim().split(/\\s+/)).filter(x => x[0]);
    if (!c.every(x => /w$/.test(x[1] || ''))) return c;
    const keep = new Set(widths.map(w => c.reduce((a, b) => Math.abs(parseInt(b[1]) - w) < Math.abs(parseInt(a[1]) - w) ? b : a)));
    return c.filter(x => keep.has(x));
  };
  for (const e of document.querySelectorAll('img,source')) {
    if (e.srcset) e.setAttribute('srcset', near(e.getAttribute('srcset')).map(x => x.join(' ')).join(', '));
  }
  for (const e of document.querySelectorAll('img')) { e.removeAttribute('loading'); e.setAttribute('decoding', 'sync'); }
  for (const v of document.querySelectorAll('video')) { v.removeAttribute('src'); v.removeAttribute('autoplay'); v.innerHTML = ''; }
  for (const e of document.querySelectorAll('*'))
    for (const a of [...e.attributes]) if (a.name.startsWith('on')) e.removeAttribute(a.name);
  document.documentElement.classList.replace('no-js', 'js');
}"""

REFS = """() => {
  const SOURCES = 'img[src],link[rel~=stylesheet][href],video[poster],input[type=image][src],image';
  const ATTR = e => ({LINK: 'href', VIDEO: 'poster', image: e.hasAttribute('href') ? 'href' : 'xlink:href'})[e.tagName] || 'src';
  const out = [];
  for (const e of document.querySelectorAll(SOURCES)) {
    const a = ATTR(e);
    out.push(e.getAttribute(a));
  }
  for (const e of document.querySelectorAll('[srcset]'))
    for (const c of e.getAttribute('srcset').split(/,\\s+/)) out.push(c.trim().split(/\\s+/)[0]);
  return out.filter(u => u && !u.startsWith('data:'));
}"""

REWRITE = """(names) => {
  const SOURCES = 'img[src],link[rel~=stylesheet][href],video[poster],input[type=image][src],image';
  const ATTR = e => ({LINK: 'href', VIDEO: 'poster', image: e.hasAttribute('href') ? 'href' : 'xlink:href'})[e.tagName] || 'src';
  for (const e of document.querySelectorAll(SOURCES)) {
    const a = ATTR(e), u = e.getAttribute(a);
    if (!u || u.startsWith('data:')) continue;
    if (names[u]) e.setAttribute(a, names[u]); else e.removeAttribute(a);
  }
  for (const e of document.querySelectorAll('[srcset]')) {
    const c = e.getAttribute('srcset').split(/,\\s+/).map(x => x.trim().split(/\\s+/)).filter(x => names[x[0]]);
    if (c.length) e.setAttribute('srcset', c.map(x => [names[x[0]], ...x.slice(1)].join(' ')).join(', '));
    else e.removeAttribute('srcset');
  }
}"""


def freeze(url: str, log=print) -> Bundle:
    files: dict[str, bytes] = {}
    names: dict[str, str] = {}
    with sync_playwright() as pw:
        proxy = os.environ.get("HTTPS_PROXY")
        browser = pw.chromium.launch(
            executable_path=os.environ.get("PAPERWEIGHT_CHROMIUM") or None,
            proxy={"server": proxy} if proxy else None,
            chromium_sandbox=os.environ.get("PAPERWEIGHT_NO_SANDBOX") != "1",
        )
        context = browser.new_context(viewport={"width": 1280, "height": 900}, locale="en-GB", reduced_motion="reduce")
        page = context.new_page()
        page.goto(url, wait_until="domcontentloaded", timeout=60_000)
        try:
            page.wait_for_load_state("load", timeout=30_000)
        except Error:
            log("still loading after 30 seconds, going on")
        page.evaluate(SCROLL)
        page.evaluate(CLEAN, list(WIDTHS))
        home = page.url

        def fetch(address: str) -> str | None:
            """Save one file and return its name in the bundle."""
            address = address.split("#")[0]
            if address in names:
                return names[address]
            names[address] = ""
            try:
                reply = context.request.get(address, timeout=30_000, headers={"referer": home, "accept": ACCEPT})
            except Error as e:
                log(f"missing: {address[:110]} {str(e).splitlines()[0][:60]}")
                return None
            kind = KINDS.get(reply.headers.get("content-type", "").split(";")[0].strip().lower())
            if not reply.ok or not kind:
                log(f"missing: {address[:110]} ({reply.status}, {reply.headers.get('content-type')})")
                return None
            data = reply.body()
            if kind == ".css":
                data = styles(data.decode("utf-8", "replace"), address, "").encode()
            name = f"a/{hashlib.sha256(data).hexdigest()[:12]}{kind}"
            files[name], names[address] = data, name
            return name

        def styles(css: str, base: str, prefix: str) -> str:
            def swap(m: re.Match) -> str:
                name = fetch(urljoin(base, (m[2] or m[4]).strip()))
                # Files sit side by side in a/, so a stylesheet there needs no folder.
                target = prefix + name.removeprefix("a/") if name else "data:,"
                return f'@import "{target}"' if m[4] else f"url({target})"

            return CSS_URL.sub(swap, css)

        local = {u: fetch(urljoin(home, u)) or "" for u in dict.fromkeys(page.evaluate(REFS))}
        page.evaluate(REWRITE, local)
        for block in page.locator("style").all():
            css = block.evaluate(
                "e => e.sheet && !e.textContent.trim() ? [...e.sheet.cssRules].map(r => r.cssText).join('') : e.textContent"
            )
            block.evaluate("(e, css) => { e.textContent = css }", styles(css, home, "a/"))
        for block in page.locator("[style*='url(']").all():
            block.evaluate("(e, css) => e.setAttribute('style', css)", styles(block.get_attribute("style"), home, "a/"))
        html = page.evaluate("() => '<!DOCTYPE html>\\n' + document.documentElement.outerHTML")
        browser.close()
    return Bundle({"index.html": html.encode(), **files}).check()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("url")
    parser.add_argument("out")
    args = parser.parse_args()
    bundle = freeze(args.url)
    bundle.to_dir(args.out)
    print(f"{urlsplit(args.url).netloc}: {len(bundle)} files, {sum(map(len, bundle.values())):,} bytes in all sizes")
