import pytest

from paperweight.baseline import free_tool
from paperweight.bundle import Bundle
from paperweight.cheats import CHEATS
from paperweight.judge import Judge
from paperweight.miner import lighten


def change(page, old, new, path="index.html"):
    out = Bundle(page)
    assert old.encode() in out[path]
    out[path] = out[path].replace(old.encode(), new.encode())
    return out


def test_the_original_passes_against_itself(judge, page):
    verdict = judge.judge(page)
    assert verdict.ok, verdict.reason
    assert verdict.bytes == judge.original_bytes


def test_same_input_gives_the_same_verdict(host, judge, page):
    answer = free_tool(page)
    again = Judge(host, page, "0xfeed", "stall")
    first, second = judge.judge(answer), again.judge(answer)
    assert first.ok and (first.bytes, first.worst) == (second.bytes, second.worst)


def test_free_tool_and_miner_both_pass_and_the_miner_is_lighter(host, judge, page):
    free, mined = judge.judge(free_tool(page)), judge.judge(lighten(host, page))
    assert free.ok, free.reason
    assert mined.ok, mined.reason
    assert mined.bytes < free.bytes < judge.original_bytes


@pytest.mark.parametrize("name", CHEATS)
def test_cheats_are_rejected(host, judge, page, name):
    verdict = judge.judge(CHEATS[name](host, page, page))
    assert not verdict.ok
    assert verdict.bytes == 0 and verdict.reason


@pytest.mark.parametrize(
    "old, new, says",
    [
        ("4,500", "4,600", "words"),
        ('href="/more"', 'href="/less"', "links"),
        ("<title>Stall", "<title>Stal", "title"),
        ('<button type="button" id="b">Reserve</button>', '<span id="b">Reserve</span>', "screen reader"),
        ('type="text"', 'type="text" value="x"', "form fields"),
    ],
)
def test_small_edits_are_named(judge, page, old, new, says):
    verdict = judge.judge(change(page, old, new))
    assert not verdict.ok and says in verdict.reason


def test_another_server_is_rejected_even_if_no_check_would_reach_it(judge, page):
    hidden = '<img hidden loading="lazy" srcset="//cdn.example/x.png 9999w"><h1>'
    assert "another server: cdn.example" in judge.judge(change(page, "<h1>", hidden)).reason


def test_more_code_is_rejected_wherever_it_hides(judge, page):
    for answer in (
        change(page, "var n = 0;", "var n = 0;" + "0;" * 400, "a.js"),
        change(page, "<h1>", "<script>" + "0;" * 400 + "</script><h1>"),
        change(page, "<h1>", '<h1 onclick="' + "0;" * 400 + '">'),
    ):
        assert "more code" in judge.judge(answer).reason


def test_a_page_that_never_loads_is_a_rejection_not_a_crash(judge):
    assert not judge.judge(Bundle({"index.html": b"<script>for(;;){}</script>"})).ok
