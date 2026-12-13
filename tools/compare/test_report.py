import json

from report import write


def results(root, name, states):
    folder = root / name
    folder.mkdir()
    cases = "".join(f'<testcase name="test_{key}_behavior">{value}</testcase>' for key, value in states)
    (folder / "static.xml").write_text(f"<testsuites><testsuite>{cases}</testsuite></testsuites>")
    (folder / "metrics.json").write_text(json.dumps({"startup": {"value": len(states), "unit": "s"}}))


def test_scores_matrix_and_gaps(tmp_path):
    spec = tmp_path / "spec"
    spec.write_text("| a01 | required | x |\n| c01 | reviewer | x |\n| t01 | excellence | x |\n"
                    "| t40 | control | x |\n| t44 | contract | x |\n")
    results(tmp_path, "pr-1", [("a01", ""), ("c01", "<error/>"), ("t40", "")])
    results(tmp_path, "pr-2", [("a01", ""), ("c01", ""), ("t44", "")])
    results(tmp_path, "ours", [("a01", "<failure/>"), ("c01", "<skipped/>"), ("t40", "")])
    write(tmp_path, spec)
    board = json.loads((tmp_path / "scoreboard.json").read_text())
    assert [r["name"] for r in board["subjects"]] == ["ours", "pr-2", "pr-1"]
    assert board["behind"] == {"a01": ["pr-2", "pr-1"], "c01": ["pr-2"]}
    assert board["subjects"][0]["scores"] == dict.fromkeys(
        ["required", "reviewer", "excellence"], {"passed": 0, "total": 1})
    assert board["matrix"]["c01"] == {"ours": "skip", "pr-1": "fail", "pr-2": "pass"}
    assert board["matrix"]["t44"]["ours"] == "missing"
    md = (tmp_path / "scoreboard.md").read_text()
    assert "| startup | 3 s | 3 s | 3 s |" in md
    assert "| t40 | control | pass | missing | pass |" in md


def test_repeated_id_keeps_failure(tmp_path):
    spec = tmp_path / "spec"
    spec.write_text("| a01 | required | x |")
    results(tmp_path, "ours", [("a01", "<failure/>"), ("a01", "")])
    write(tmp_path, spec)
    board = json.loads((tmp_path / "scoreboard.json").read_text())
    assert board["matrix"]["a01"]["ours"] == "fail"
