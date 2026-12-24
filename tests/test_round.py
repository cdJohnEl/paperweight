"""A whole round: a good miner, a copier, a cheat and a miner that only runs the free tool."""

from paperweight.baseline import free_tool
from paperweight.cheats import small_print
from paperweight.miner import lighten
from paperweight.scoring import to_weights
from paperweight.validator import Answer, Validator


def test_round(host, page):
    good = lighten(host, page)
    validator = Validator(host, {"stall": page})
    answers = {
        "stall": [
            Answer("good", 100, good),
            Answer("copier", 101, good),
            Answer("cheat", 90, small_print(host, page, good)),
            Answer("lazy", 95, free_tool(page)),
        ]
    }
    reports, burned = validator.run_round(answers, "0x01")
    report = reports["stall"]
    assert report.result.winner.hotkey == "good"
    assert set(validator.standing) == {"good"}
    assert not report.verdicts["cheat"].ok and report.verdicts["lazy"].ok
    weights = to_weights(validator.standing, {"owner": 0, "good": 1, "copier": 2, "cheat": 3, "lazy": 4}, 0)
    assert weights.keys() == {0, 1}

    # The same answer again beats nothing: the bar has moved to it.
    reports, burned = validator.run_round(answers, "0x02")
    assert reports["stall"].result.winner is None and burned == 1
