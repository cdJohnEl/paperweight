"""Command line: weigh a page, make one lighter, or run a miner or validator."""

from __future__ import annotations

import argparse
import functools
import http.server
import json
import threading
import time
from pathlib import Path

from .bundle import Bundle
from .judge import Judge
from .miner import mine
from .protocol import Clock, Fetcher, Lock, Unopened, digest, manifest, open_lock
from .render import BrowserHost
from .scoring import to_weights
from .shopminer import mine as mine_live
from .validator import Answer, Validator


def load_pages(root: str) -> dict[str, Bundle]:
    return {p.name: Bundle.from_dir(p) for p in sorted(Path(root).iterdir()) if (p / "index.html").exists()}


def weigh(args) -> int:
    original, candidate = Bundle.from_dir(args.original), Bundle.from_dir(args.candidate)
    with BrowserHost() as host:
        judge = Judge(host, original, args.seed, Path(args.original).name)
        verdict = judge.judge(candidate)
    print(f"original   {judge.original_bytes:>12,} bytes")
    if not verdict.ok:
        print(f"rejected   {verdict.reason}" + (f" ({verdict.screen})" if verdict.screen else ""))
        return 1
    print(f"candidate  {verdict.bytes:>12,} bytes, accepted")
    return 0


def lighten_one(args) -> int:
    original = Bundle.from_dir(args.original)
    with BrowserHost() as host:
        answer = (mine_live if args.live else mine)(host, original, Path(args.original).name, log=print)
    if answer is None:
        print("no answer that passes the self-check")
        return 1
    answer.to_dir(args.out)
    return 0


def _chain(args):
    import bittensor as bt

    from .chain import Chain

    return Chain(args.netuid, args.network, bt.Wallet(args.wallet, args.hotkey, args.wallet_path))


def run_miner(args, chain=None) -> int:
    """Answer every page, lock the hash, and publish the files once the lock has closed."""
    chain, pages, public = chain or _chain(args), load_pages(args.pages), Path(args.public)
    public.mkdir(parents=True, exist_ok=True)
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(public))
    server = http.server.ThreadingHTTPServer(("0.0.0.0", args.port), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    me = chain.wallet.hotkey.ss58_address
    if args.answers:
        answers = {p: b for p, b in load_pages(args.answers).items() if p in pages}
    else:
        with BrowserHost() as host:
            answers = {p: a for p, b in pages.items() if (a := mine(host, b, p, log=print))}
    done = -1
    while True:
        clock = Clock.at(chain.block())
        if clock.number != done and chain.block() < clock.lock_block - 5:
            raw = manifest(clock.number, me, answers)
            chain.lock(Lock(clock.number, digest(raw), args.url))
            print(f"round {clock.number}: locked {digest(raw)[:16]}, opens after block {clock.lock_block}")
            while chain.block() <= clock.lock_block:
                time.sleep(chain.block_time)
            folder = public / str(clock.number)
            folder.mkdir(exist_ok=True)
            for page, bundle in answers.items():
                (folder / f"{page}.zip").write_bytes(bundle.to_zip())
            (folder / "manifest.json").write_bytes(raw)
            done = clock.number
            if args.once:
                print("Files are being served. Press Ctrl+C to stop.", flush=True)
                threading.Event().wait()
                return 0
        time.sleep(chain.block_time)


def run_validator(args, chain=None) -> int:
    """Wait for the seed block, open the locks, judge, and set weights."""
    chain, pages, state = chain or _chain(args), load_pages(args.pages), Path(args.state)
    fetch = Fetcher(allow_private=args.allow_private).get
    with BrowserHost() as host:
        validator = Validator(host, pages)
        if (state / "standing.json").exists():
            validator.standing = json.loads((state / "standing.json").read_text())
            validator.records = {p: Bundle.from_dir(state / p) for p in pages if (state / p).exists()}
        done = -1
        while True:
            clock = Clock.at(chain.block())
            if clock.number == done or chain.block() < clock.seed_block + args.grace:
                time.sleep(chain.block_time)
                continue
            answers: dict[str, list[Answer]] = {p: [] for p in pages}
            for hotkey, (block, lock) in chain.locks(clock).items():
                try:
                    for page, bundle in open_lock(lock, hotkey, list(pages), fetch).items():
                        answers[page].append(Answer(hotkey, block, bundle))
                except Unopened as e:
                    print(f"{hotkey[:8]}: {e}")
            reports, burned = validator.run_round(answers, chain.block_hash(clock.seed_block))
            if not reports:
                print(f"round {clock.number}: no page could be judged, so no weights were set")
                done = clock.number
                if args.once:
                    return 1
                continue
            for page, r in reports.items():
                won = f"{r.result.winner.hotkey[:8]} at {r.result.winner.bytes:,}" if r.result.winner else "nobody"
                print(f"round {clock.number} {page}: bar {r.result.bar:,}, won by {won}")
                for hotkey, v in r.verdicts.items():
                    if not v.ok:
                        print(f"    {hotkey[:8]} rejected: {v.reason}")
            chain.set_weights(to_weights(validator.standing, chain.uids(), args.burn_uid))
            print(f"round {clock.number}: weights set, {burned:.0%} of this round burned")
            state.mkdir(parents=True, exist_ok=True)
            (state / "standing.json").write_text(json.dumps(validator.standing))
            for page, bundle in validator.records.items():
                bundle.to_dir(state / page)
            done = clock.number
            if args.once:
                return 0


def main() -> int:
    parser = argparse.ArgumentParser(prog="paperweight", description=__doc__)
    sub = parser.add_subparsers(required=True)

    p = sub.add_parser("weigh", help="judge a lighter copy against the original")
    p.add_argument("original")
    p.add_argument("candidate")
    p.add_argument("--seed", default="practice", help="block hash that decides the checks")
    p.set_defaults(run=weigh)

    p = sub.add_parser("lighten", help="make a page lighter with the reference miner")
    p.add_argument("original")
    p.add_argument("out")
    p.add_argument("--live", action="store_true", help="for a page saved from the web with tools/freeze.py")
    p.set_defaults(run=lighten_one)

    for name, run, text in (("miner", run_miner, "compete"), ("validator", run_validator, "judge and set weights")):
        p = sub.add_parser(name, help=text)
        p.add_argument("--netuid", type=int, required=True)
        p.add_argument("--network", default="test")
        p.add_argument("--wallet", default="default")
        p.add_argument("--hotkey", default="default")
        p.add_argument("--wallet-path", default=str(Path.home() / ".bittensor" / "wallets"))
        p.add_argument("--pages", default="pages")
        p.add_argument("--once", action="store_true", help="stop after one round")
        p.set_defaults(run=run)
        if name == "miner":
            p.add_argument("--url", required=True, help="public address of this miner, such as http://203.0.113.5:8080")
            p.add_argument("--port", type=int, default=8080)
            p.add_argument("--public", default="public")
            p.add_argument("--answers", help="folder of finished answers, one per page, instead of the reference miner")
        else:
            p.add_argument("--state", default="state")
            p.add_argument("--burn-uid", type=int, default=0, help="UID of the subnet owner")
            p.add_argument("--grace", type=int, default=10, help="blocks to let miners publish")
            p.add_argument("--allow-private", action="store_true", help="for a local chain only")
    args = parser.parse_args()
    return args.run(args)


if __name__ == "__main__":
    raise SystemExit(main())
