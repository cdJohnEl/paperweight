import pytest

from paperweight.scoring import Entry, carry, round_shares, settle_page, to_weights


def share(results, *hotkeys):
    shares, _ = round_shares(results)
    return sum(shares.get(h, 0) for h in hotkeys)


def test_nothing_is_paid_for_matching_the_free_tool():
    result = settle_page("p", 1000, [Entry("a", 1000, 1), Entry("b", 998, 1)])
    assert result.winner is None and result.payout == 0


def test_pay_grows_with_the_saving():
    pay = [settle_page("p", 8000, [Entry("a", b, 1)]).payout for b in (6000, 4000, 2000, 1000, 500)]
    assert pay == sorted(pay)
    assert pay[1] == pytest.approx(1 / 3) and pay[3] == 1 and pay[4] == 1


def test_a_copy_locked_later_earns_nothing():
    result = settle_page("p", 1000, [Entry("copy", 400, 20), Entry("maker", 400, 10)])
    assert result.winner.hotkey == "maker"


def test_shaving_a_few_bytes_off_someone_elses_answer_earns_nothing():
    result = settle_page("p", 100_000, [Entry("maker", 40_000, 10), Entry("shaver", 39_900, 20)])
    assert result.winner.hotkey == "maker"


def test_more_registrations_never_earn_more():
    honest = Entry("rival", 500, 5)
    one = [settle_page("p", 1000, [Entry("me", 400, 9), honest])]
    many = [settle_page("p", 1000, [Entry("me", 400, 9), Entry("me2", 401, 9), Entry("me3", 420, 9), honest])]
    assert share(many, "me", "me2", "me3") <= share(one, "me")


def test_unearned_pay_is_burned():
    results = [settle_page("p", 1000, [Entry("a", 500, 1)]), settle_page("q", 1000, [])]
    shares, burned = round_shares(results)
    assert sum(shares.values()) + burned == pytest.approx(1)
    weights = to_weights(shares, {"owner": 0, "a": 3}, burn_uid=0)
    assert weights[3] == pytest.approx(1 / 6) and sum(weights.values()) == pytest.approx(1)


def test_standing_fades_without_new_wins():
    standing = {}
    for _ in range(30):
        standing = carry(standing, {"a": 1.0})
    assert standing["a"] > 0.99
    for _ in range(10):
        standing = carry(standing, {})
    assert standing["a"] < 0.12


def test_deregistered_miners_are_dropped_to_the_burn():
    assert to_weights({"gone": 1.0}, {"owner": 0}, burn_uid=0) == {0: 1.0}
