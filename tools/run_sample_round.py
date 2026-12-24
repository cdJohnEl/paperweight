"""Run one full round on the sample pages and save everything the demo site shows.

    python tools/run_sample_round.py mine second-shelf     # slow part, one page
    python tools/run_sample_round.py judge second-shelf

Nothing in the output is typed in by hand: sizes, checks and rejection reasons all
come from the judge.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

from paperweight.baseline import free_tool
from paperweight.bundle import Bundle
from paperweight.cheats import CHEATS
from paperweight.judge import Judge
from paperweight.miner import mine
from paperweight.render import BrowserHost
from paperweight.scoring import Entry, settle_page

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "site" / "round"
SEED = "paperweight sample round 1"  # stands in for a block hash


def without_jquery(page: str, answer: Bundle) -> Bundle:
    """The second miner: same images, scripts rewritten by hand."""
    script = (ROOT / "examples" / "by-hand" / f"{page}.js").read_text().strip()
    out = Bundle({p: d for p, d in answer.items() if not p.endswith(".js")})
    html = re.sub(r'\s*<script src="[^"]+"></script>', "", answer["index.html"].decode())
    out["index.html"] = html.replace("</body>", f"<script>{script}</script></body>").encode()
    return out


def save_shot(image, name: str, width: int) -> None:
    if image.width > width:
        image = image.resize((width, round(image.height * width / image.width)))
    image.save(OUT / name, "WEBP", quality=88, method=6)


def main(what: str, page: str) -> None:
    original = Bundle.from_dir(ROOT / "pages" / page)
    here = OUT / page
    with BrowserHost() as host:
        if what == "mine":
            answer = mine(host, original, page, log=print)
            assert answer, "the reference miner found no answer"
            answer.to_dir(here / "reference")
            without_jquery(page, answer).to_dir(here / "by-hand")
            return

        judge = Judge(host, original, SEED, page)
        reference, by_hand = Bundle.from_dir(here / "reference"), Bundle.from_dir(here / "by-hand")
        verdicts = {
            n: judge.judge(b) for n, b in (("free", free_tool(original)), ("reference", reference), ("byHand", by_hand))
        }
        for name, verdict in verdicts.items():
            assert verdict.ok, f"{name}: {verdict.reason}"
        result = settle_page(
            page,
            min(judge.original_bytes, verdicts["free"].bytes),
            [Entry("reference", verdicts["reference"].bytes, 1), Entry("byHand", verdicts["byHand"].bytes, 2)],
        )
        cheats = []
        for i, (name, make) in enumerate(CHEATS.items()):
            verdict = judge.judge(make(host, original, by_hand))
            assert not verdict.ok, f"{name} got through"
            cheats.append({"name": name, "reason": verdict.reason, "screen": verdict.screen})
            if verdict.visits:
                shot = verdict.visits[-1].states[-1].shot
                if verdict.looks and not verdict.looks[-1].ok:  # show the spot the checker objected to
                    density = verdict.visits[-1].screen.density
                    x, y = (max(0, v * density - 160) for v in verdict.looks[-1].where)
                    shot = shot.crop((x, y, min(x + 460, shot.width), min(y + 340, shot.height)))
                save_shot(shot, f"{page}-cheat-{i}.webp", 700)
                cheats[-1]["shot"] = f"{page}-cheat-{i}.webp"
        for k, screen in enumerate(judge.screens):
            save_shot(judge.reference[k].states[0].shot, f"{page}-{screen.name}-before.webp", 1400)
            save_shot(verdicts["byHand"].visits[k].states[0].shot, f"{page}-{screen.name}-after.webp", 1400)
        original.to_dir(here / "original")
        report = {
            "page": page,
            "seed": SEED,
            "original": judge.original_bytes,
            "free": verdicts["free"].bytes,
            "reference": verdicts["reference"].bytes,
            "byHand": verdicts["byHand"].bytes,
            "winner": result.winner.hotkey,
            "payout": result.payout,
            "worst": verdicts["byHand"].worst,
            "screens": [
                {
                    "name": s.name,
                    "width": s.width,
                    "height": s.height,
                    "density": s.density,
                    "before": judge.reference[k].bytes,
                    "after": verdicts["byHand"].visits[k].bytes,
                    "steps": [str(x) for x in judge.walks[k]],
                }
                for k, s in enumerate(judge.screens)
            ],
            "cheats": cheats,
        }
        (OUT / f"{page}.json").write_text(json.dumps(report, indent=1, ensure_ascii=False))
        print(json.dumps({k: report[k] for k in ("original", "free", "reference", "byHand", "payout")}))


if __name__ == "__main__":
    main(*sys.argv[1:])
