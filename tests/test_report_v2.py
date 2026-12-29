"""The second locked test's report, and the decision rule fixed before it ran."""

import json

import pytest

from eval.bench import report_v2


@pytest.mark.parametrize("low, diff, ships", [(0.01, 0.0, True), (0.01, 0.2, True),
                                              (0.0, 0.2, False), (-0.1, 0.2, False), (0.1, -0.01, False)])
def test_decision_follows_the_protocol(low, diff, ships):
    assert report_v2.decide({"low": low}, {"diff": diff})[0] is ships


def write(folder, before, after, sha=("x",) * 4, skipped={"p": "not run"}):
    """Runs over len(before) numeric rows plus one prose row and one refusal."""
    ids = [f"q{i}" for i in range(len(before))]
    for n, (preset, good) in enumerate((("dense_filter", before), ("units", after))):
        questions = [{"id": i, "type": "numeric", "metrics": {"complete_sent": float(g), "passages_sent": 5}}
                     for i, g in zip(ids, good)]
        questions.append({"id": "p", "type": "prose", "metrics": {"complete_sent": 1.0, "passages_sent": 5}})
        (folder / f"retrieval_test_{preset}.json").write_text(json.dumps(
            {"benchmark_sha256": sha[n], "questions": questions}))
    for n, (system, good) in enumerate((("previous", before), ("final", after))):
        rows = [{"id": i, "type": "numeric", "correct": g, "abstained": not g, "error": None}
                for i, g in zip(ids, good)]
        rows += [{"id": "u", "type": "unanswerable", "correct": True, "abstained": True, "error": None}]
        (folder / f"answers_test_{system}.score.json").write_text(json.dumps(
            {"benchmark_sha256": sha[2 + n], "skipped": skipped, "rows": rows, "header": {"model": "m"}}))


def test_report_counts_fixed_and_broken_questions(tmp_path):
    write(tmp_path, [True] + [False] * 9, [False] + [True] * 9)
    text, outcome = report_v2.build(tmp_path)
    assert (outcome["fixed"], outcome["broke"], outcome["ships"]) == (9, 1, True)
    assert "new search ships" in text and "| 11 |" in text  # prose is left out of the answers
    assert "refused (lower is better) | 0.900 | 0.100" in text  # the right refusal is not counted


def test_reread_changes_the_second_figure_only(tmp_path):
    write(tmp_path, [False] * 4, [True] * 4)
    change = {"id": "q1", "system": "final", "correct": False, "why": "Wrong year."}
    data = {"note": "Read.", "read": {"previous": 4, "final": 4}, "corrections": [change]}
    (tmp_path / "reread.json").write_text(json.dumps(data))
    text, outcome = report_v2.build(tmp_path)
    assert (outcome["answers"]["new"], outcome["reread"]["new"]) == (1.0, 0.8)
    assert "| q1 | new | wrong | Wrong year. |" in text
    data["corrections"] = [{**change, "correct": True}]  # the scorer already says so
    (tmp_path / "reread.json").write_text(json.dumps(data))
    with pytest.raises(SystemExit, match="does not match"):
        report_v2.build(tmp_path)


def test_report_refuses_runs_that_do_not_belong_together(tmp_path):
    write(tmp_path, [True], [True], sha=("x", "x", "x", "y"))
    with pytest.raises(SystemExit, match="different versions"):
        report_v2.build(tmp_path)


def test_report_waits_for_every_question_but_prose(tmp_path):
    write(tmp_path, [True], [True], skipped={"p": "not run", "q9": "not run"})
    with pytest.raises(SystemExit, match="not finished"):
        report_v2.build(tmp_path)
