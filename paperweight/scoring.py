"""From verdicts to weights.

One winner per page. The page's share of the round is paid in proportion to how
far the winner got past the bar, and whatever is not earned is burned.

    gain   = log2(bar / bytes)            1 means half the bar, 3 means an eighth
    payout = share of the page x min(1, gain / FULL_PAY_GAIN)

The bar is the lighter of the free tool's answer and the best answer accepted in
any earlier round, so the same saving is never paid for twice.
"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass

FULL_PAY_GAIN = 3.0
TIE = 0.005  # answers within half a percent are the same answer; the earlier one wins
MEMORY = 0.8  # how much of the previous rounds' standing carries over


@dataclass(frozen=True)
class Entry:
    hotkey: str
    bytes: int
    block: int  # when the answer was locked on chain


@dataclass(frozen=True)
class PageResult:
    page: str
    bar: int
    winner: Entry | None
    payout: float  # 0 to 1, fraction of this page's share


def settle_page(page: str, bar: int, passed: list[Entry]) -> PageResult:
    """``passed`` holds only entries the judge accepted."""
    better = [e for e in passed if 0 < e.bytes < bar * (1 - TIE)]
    if not better:
        return PageResult(page, bar, None, 0.0)
    lightest = min(e.bytes for e in better)
    tied = [e for e in better if e.bytes <= lightest * (1 + TIE)]
    winner = min(tied, key=lambda e: (e.block, e.bytes, e.hotkey))
    gain = math.log2(bar / winner.bytes)
    return PageResult(page, bar, winner, min(1.0, gain / FULL_PAY_GAIN))


def round_shares(results: list[PageResult]) -> tuple[dict[str, float], float]:
    """Shares per hotkey, and the share that is burned. Together they make 1."""
    shares: dict[str, float] = defaultdict(float)
    for r in results:
        if r.winner:
            shares[r.winner.hotkey] += r.payout / len(results)
    return dict(shares), 1.0 - sum(shares.values())


def carry(standing: dict[str, float], fresh: dict[str, float]) -> dict[str, float]:
    """Blend this round into the running standing. Burn is implied by the gap to 1."""
    keys = standing.keys() | fresh.keys()
    mixed = {k: MEMORY * standing.get(k, 0.0) + (1 - MEMORY) * fresh.get(k, 0.0) for k in keys}
    return {k: v for k, v in mixed.items() if v > 1e-6}


def to_weights(standing: dict[str, float], uids: dict[str, int], burn_uid: int) -> dict[int, float]:
    """Weights per UID. The unearned part goes to the subnet owner's UID, where the chain burns it."""
    weights: dict[int, float] = defaultdict(float)
    for hotkey, share in standing.items():
        if hotkey in uids and uids[hotkey] != burn_uid:
            weights[uids[hotkey]] += share
    weights[burn_uid] = max(0.0, 1.0 - sum(weights.values()))
    return dict(weights)
