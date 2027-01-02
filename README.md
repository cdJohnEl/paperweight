# Paperweight

**A Bittensor subnet that pays for lighter web pages.** Heavy pages cost visitors money and time, and optimisers have to be cautious because nobody checks each result. On Paperweight, miners compete to make a page as light as they can, and a real browser checks every answer. If a visitor could notice any difference, the miner earns nothing.

[See it live](https://paperweight-zeta.vercel.app)

![The same shop page before and after, with its weight at each step](docs/demo.webp)

| Sample page | Original | Free tool | Reference miner | Second miner |
|---|---|---|---|---|
| Shop | 1.93 MB | 1.22 MB | 233 KB | **163 KB** |
| Travel guide | 3.43 MB | 2.13 MB | 661 KB | **591 KB** |
| Race sign-up | 1.78 MB | 1.03 MB | 376 KB | **305 KB** |

These come from one sample round on one machine, on three pages we made for testing. The "free tool" is what a site can already do for itself with one command, and miners are only paid for what they save beyond it. The second miner is the first one's answer with its scripts [rewritten by hand](examples/by-hand).

## On real pages

On 2 January 2027 we saved the home pages of three small online shops and a fashion directory and ran the same contest on them. These pages already use modern image formats, so the free tool finds almost nothing.

| Home page | Original, without scripts | Free tool | Our miner | Less to download |
|---|---|---|---|---|
| Fashion shop | 2.17 MB | 2.17 MB | **961 KB** | 56% |
| Fashion directory | 798 KB | 798 KB | **397 KB** | 50% |
| Candle shop | 1.33 MB | 1.33 MB | **424 KB** | 68% |
| Perfume shop | 1.30 MB | 1.27 MB | **410 KB** | 68% |

Each number is the mean over three sets of checks the miner had not seen, and every answer in the table passed all three. What to know before reading too much into them:

- The pages were saved without their scripts, so the weight of scripts is not counted and was not reduced. Styles were tidied but no rule was removed, because the live page's scripts may need it.
- The fashion shop's page is long, with 173 pictures in use. Its first answer failed an unseen check: the weave of a bag had visibly blurred. We made the miner more careful, ran all four pages again, and judged them on new checks.
- We ran the miner and the judge ourselves, on one computer, not on the subnet. The owners were not involved, so we do not name them or publish their pages.

Real pages also showed four faults in the judge: smooth scrolling, the browser's own form warnings, forms that leave the page, and spacing inside hidden links. All four are fixed and [tested](tests/test_live_pages.py).

Try it on your own page:

```bash
python tools/freeze.py https://your-shop.example /tmp/shop
paperweight lighten --live /tmp/shop /tmp/shop-light     # 2 to 30 minutes, by the number of pictures
paperweight weigh /tmp/shop /tmp/shop-light
```

## How it works

```mermaid
sequenceDiagram
    participant M as Miner
    participant C as Chain
    participant V as Validator
    M->>M: make each page lighter
    M->>C: lock one hash, tied to its own hotkey
    Note over C: lock closes at block 240 of 360
    C->>V: hash of block 243 fixes the screens and the presses
    M->>V: publish the locked files
    V->>V: open both pages in Chromium, look, press, look again
    V->>V: weigh what passed, one winner per page
    V->>C: set weights, burn what was not earned
```

- **Nobody knows the checks in advance.** Screen sizes and button presses come from a block that does not exist yet when answers are locked. Validators have no secret to leak.
- **Same page or nothing.** Words, links, form fields, screen reader output, layout and looks all have to match, before and after the page is used. Looks are judged on the worst 8 by 8 pixel tile, not the average.
- **Paid only for progress.** The bar is the free tool or the best earlier answer, whichever is lighter. If nobody beats it, that share is burned.

The full mechanism, the attacks we tried and what is still unsolved are in [docs/mechanism.md](docs/mechanism.md). Who pays for this is in [docs/go-to-market.md](docs/go-to-market.md), and the short pitch is [docs/pitch.pdf](docs/pitch.pdf).

## Try it

Needs Python 3.10 or newer.

```bash
git clone https://github.com/cdJohnEl/paperweight && cd paperweight
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
playwright install --with-deps chromium

paperweight lighten pages/second-shelf /tmp/lighter     # the reference miner, a few minutes
paperweight weigh pages/second-shelf /tmp/lighter       # the judge
pytest                                                  # includes every cheat, about two minutes
python -m http.server -d site 8000                      # the demo page
```

Now try to cheat: change one digit in `/tmp/lighter/index.html` and weigh it again.

Chromium's sandbox is on, because miners' pages are untrusted. Inside a container that runs as root it cannot start; there, and only for pages you trust, set `PAPERWEIGHT_NO_SANDBOX=1`.

## Run it on a subnet

```bash
paperweight miner     --netuid N --network test --wallet W --hotkey H --url http://YOUR_PUBLIC_IP:8080
paperweight validator --netuid N --network test --wallet W --hotkey H
```

Miners with their own optimiser pass a folder of finished pages with `--answers`.

To see a whole round without a wallet or test funds, use a local chain (Docker, about five minutes):

```bash
docker run -d -p 9944:9944 ghcr.io/raofoundation/subtensor-localnet:testnet
python tools/first_round.py --network local
```

It creates a subnet, registers two miners, runs one round on all three pages and prints the weights. In our run the by-hand answers won every page and got 14.5% of the weight, with 85.5% going to the owner's UID to burn. That is by design in a first round: standing builds up at 20% of each round's pay, so one lucky round is not worth much. The script turns off hidden weights on the local chain, because they need an outside randomness service.

The same script sets up the public test network: see [docs/testnet.md](docs/testnet.md).

Built for Bittensor SDK 11. Locks use [channel commitments](https://www.bittensor.com/docs/guides/channel-commitments) and are read as of the lock block.

## What is real today

| Part | State |
|---|---|
| Judge, scoring, burn, reference miner | Working and tested |
| Lock, reveal and verification | Working, in tests, on a local chain and on testnet |
| Four real home pages | Made lighter and judged, without scripts, outside the subnet |
| Six cheats | Built and rejected, in the tests and on the demo page |
| Chain adapter (`paperweight/chain.py`) | One full round on a local chain and one on testnet (round 24308, three pages judged, hidden weights sent at block 8751154 and since revealed by the chain: 14.5% to the winning miner, 85.5% to the owner's UID to burn) |
| Testnet NetUID | **795**, registered at block 8747173 and active, with two miners |
| Payment in Gamma, customer API | Planned |

## Layout

| Path | What it is |
|---|---|
| `paperweight/judge.py`, `render.py`, `look.py`, `probes.py` | The judge: draw checks, open pages, compare |
| `paperweight/scoring.py`, `validator.py` | Winners, bar, burn, weights |
| `paperweight/protocol.py`, `chain.py` | Locks, reveals, Bittensor |
| `paperweight/miner.py`, `baseline.py`, `cheats.py` | Reference miner, free tool, attacks |
| `tools/freeze.py`, `paperweight/shopminer.py` | Save a live page, and the miner for such pages |
| `pages/` | Three sample pages |
| `site/` | The demo page and the sample round's files |

## Credits

Everything here was written during the 2026 Bittensor Global Hackathon, with Claude Code as the coding assistant. Sample photos come from the [CLIC 2025](https://clic2025.compression.cc/) set (Unsplash License) and [GB82](https://github.com/imazen/codec-corpus) (CC0). The sample pages use Bootstrap and jQuery (MIT) and open fonts (SIL OFL). Code is MIT licensed.
