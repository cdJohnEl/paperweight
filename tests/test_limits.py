from playwright.sync_api import Error

from paperweight import render
from paperweight.bundle import Bundle
from paperweight.judge import Judge
from paperweight.render import PATIENT, STEP_TIMEOUT, Visit
from paperweight.scoring import carry
from paperweight.validator import Answer, Validator


def test_the_limit_follows_the_original():
    assert Visit(None, slowest=100).limit == STEP_TIMEOUT
    assert Visit(None, slowest=4000).limit == 12_000
    assert Visit(None, slowest=59_000).limit == PATIENT


def test_a_slow_computer_still_judges(host, page, monkeypatch):
    """Every screenshot takes longer than the old fixed limit, for the original and for the copy."""
    monkeypatch.setattr(render, "STEP_TIMEOUT", 50)
    judge = Judge(host, page, "0xfeed", "stall")
    assert judge.judge(page).ok


def test_a_page_that_hangs_is_rejected(host, page):
    judge = Judge(host, page, "0xfeed", "stall")
    # The same amount of code as the original, but it never gives the browser back.
    loop = b"setTimeout(function(){for(;;);},9)"
    stuck = Bundle({**dict(page.items()), "a.js": loop})
    verdict = judge.judge(stuck)
    assert not verdict.ok
    assert "did not load" in verdict.reason or "could not" in verdict.reason
    assert judge.judge(page).ok  # and the next answer is still judged


def test_the_browser_comes_back_after_a_crash(host, page):
    host.browser.close()
    assert Judge(host, page, "0xfeed", "stall").judge(page).ok


def test_one_bad_page_does_not_end_the_round(host, page, monkeypatch):
    real, bad = host.visit, Bundle({**dict(page.items()), "extra.css": b"p{}"})

    def visit(bundle, *how):
        if bundle is bad:
            raise Error("Timeout")
        return real(bundle, *how)

    monkeypatch.setattr(host, "visit", visit)
    validator = Validator(host, {"bad": bad, "good": page})
    reports, _ = validator.run_round({"good": [Answer("5A", 1, page)]}, "0xfeed")
    assert list(reports) == ["good"]

    validator = Validator(host, {"bad": bad}, standing={"5A": 0.5})
    assert validator.run_round({}, "0xfeed") == ({}, 0.0)
    assert validator.standing == {"5A": 0.5} != carry({"5A": 0.5}, {})
