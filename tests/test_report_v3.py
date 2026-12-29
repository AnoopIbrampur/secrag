"""The answer-fit report, and its decision rule, fixed before the locked test ran."""

import pytest

from eval.bench import report_v3


def rows(removed=0, lost=0, right=0, wrong=0):
    def some(n, before, after):
        return [{"id": f"{before}-{after}-{i}", "type": "numeric", "before": before, "after": after} for i in range(n)]

    return (some(removed, "wrong", "refused") + some(lost, "right", "refused")
            + some(right, "right", "right") + some(wrong, "wrong", "wrong"))


@pytest.mark.parametrize("removed, lost, right, wrong, ships", [
    (10, 0, 110, 20, True),    # clear gain
    (16, 4, 100, 20, True),    # 4 of 140 is under the limit
    (10, 4, 106, 20, False),   # under the limit, but not clearly more removed than lost
    (20, 5, 105, 10, False),   # a gain, but 5 of 140 is over the limit
    (1, 0, 129, 10, False),    # too few to tell
    (0, 0, 130, 10, False),    # does nothing
    (3, 3, 124, 10, False),    # refuses at random
])
def test_the_rule(removed, lost, right, wrong, ships):
    effect = report_v3.effect(rows(removed, lost, right, wrong))
    assert (effect["n"], effect["removed"], effect["lost"]) == (140, removed, lost)
    assert report_v3.decide(effect)[0] is ships


def test_refusing_everything_fails():
    assert not report_v3.decide(report_v3.effect(rows(removed=30, lost=110)))[0]


def test_a_reread_changes_the_verdict_but_not_the_refusal():
    before = rows(removed=1, right=1)
    after = report_v3.corrected(before, [{"id": "wrong-refused-0", "correct": True}])
    assert report_v3.effect(after)["lost"] == 1 and report_v3.effect(after)["removed"] == 0
    with pytest.raises(SystemExit):
        report_v3.corrected(before, [{"id": "missing", "correct": True}])


def test_the_reread_must_cover_every_refusal_and_reports_the_lenient_verdict():
    before = rows(removed=9, lost=1, right=105, wrong=17)
    ids = [r["id"] for r in before if r["after"] == "refused"]
    data = {"corrections": [], "refused": {"incomplete": ids}, "borderline": ids[:2]}
    text = "\n".join(report_v3.what_was_refused(before, data))
    assert "removed 7 and lost 3" in text and "not have passed" in text
    with pytest.raises(SystemExit):
        report_v3.what_was_refused(before, {**data, "refused": {"incomplete": ids[1:]}})
