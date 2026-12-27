"""One round, from opened answers to weights."""

from __future__ import annotations

from dataclasses import dataclass, field

from playwright.sync_api import Error

from .baseline import free_tool
from .bundle import Bundle
from .judge import Judge, Verdict
from .render import BrowserHost
from .scoring import Entry, PageResult, carry, round_shares, settle_page


@dataclass(frozen=True)
class Answer:
    hotkey: str
    block: int
    bundle: Bundle


@dataclass
class PageReport:
    result: PageResult
    original_bytes: int
    free_bytes: int
    verdicts: dict[str, Verdict] = field(default_factory=dict)


@dataclass
class Validator:
    """Keeps the two things that outlive a round: the standing, and the best answer per page."""

    host: BrowserHost
    pages: dict[str, Bundle]
    standing: dict[str, float] = field(default_factory=dict)
    records: dict[str, Bundle] = field(default_factory=dict)

    def judge_page(self, page: str, answers: list[Answer], block_hash: str) -> PageReport:
        judge = Judge(self.host, self.pages[page], block_hash, page)
        free = judge.judge(free_tool(self.pages[page]))
        bar = min(judge.original_bytes, free.bytes if free.ok else judge.original_bytes)
        if page in self.records:  # weighed again under today's checks
            record = judge.judge(self.records[page])
            bar = min(bar, record.bytes if record.ok else bar)

        # The same bytes are judged once, however many miners send them.
        seen: dict[str, Verdict] = {}
        verdicts: dict[str, Verdict] = {}
        for a in answers:
            key = a.bundle.digest
            if key not in seen:
                seen[key] = judge.judge(a.bundle)
            verdicts[a.hotkey] = seen[key]
        passed = [Entry(a.hotkey, verdicts[a.hotkey].bytes, a.block) for a in answers if verdicts[a.hotkey].ok]
        result = settle_page(page, bar, passed)
        if result.winner:
            self.records[page] = next(a.bundle for a in answers if a.hotkey == result.winner.hotkey)
        return PageReport(result, judge.original_bytes, free.bytes if free.ok else 0, verdicts)

    def run_round(self, answers: dict[str, list[Answer]], block_hash: str) -> tuple[dict[str, PageReport], float]:
        """Judge every page, update the standing, and return the reports and the burned share.

        A page whose original this computer cannot open is left out, and the others share the round.
        With no page judged at all, the standing stays as it was.
        """
        reports: dict[str, PageReport] = {}
        for p in self.pages:
            try:
                reports[p] = self.judge_page(p, answers.get(p, []), block_hash)
            except Error as e:
                print(f"{p}: left out of this round, the browser could not open the original. {e}")
        if not reports:
            return {}, 0.0
        shares, burned = round_shares([r.result for r in reports.values()])
        self.standing = carry(self.standing, shares)
        return reports, burned
