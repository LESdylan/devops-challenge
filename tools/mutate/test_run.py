import sys

import pytest

from run import apply, selection, status, trial


def mutant():
    return dict(id="sample", file="manifest", find=r"^port: (80)$", replace=r"wrong: \1",
                why="Changes the port field", tests="-k a04")


def test_multiline_replacement(tmp_path):
    path = tmp_path / "manifest"
    path.write_text("hello\nport: 80\n")
    apply(tmp_path, mutant())
    assert path.read_text() == "hello\nwrong: 80\n"


@pytest.mark.parametrize("count", [0, 2])
def test_exactly_once(tmp_path, count):
    path = tmp_path / "manifest"
    original = "port: 80\n" * count
    path.write_text(original)
    with pytest.raises(ValueError, match=f"exactly one match, saw {count}"):
        apply(tmp_path, mutant())
    assert path.read_text() == original


@pytest.mark.parametrize("code,outcome", [(0, "SURVIVED"), (1, "KILLED"), (2, "ERROR"), (5, "ERROR")])
def test_exit_status_from_fake_pytest(tmp_path, code, outcome):
    path = tmp_path / "manifest"
    path.write_text("port: 80\n")
    fake = ("import os,sys,pathlib; assert sys.argv[1:] == ['-k','a04']; "
            "assert os.environ['SUBJECT_NAME']=='mutant-sample'; "
            "assert (pathlib.Path(os.environ['SUBJECT_ROOT'])/'manifest').read_text()=='wrong: 80\\n'; "
            f"sys.exit({code})")
    assert trial(mutant(), [sys.executable, "-c", fake], tmp_path)["status"] == outcome
    assert path.read_text() == "port: 80\n"


def test_delete_and_node_selection(tmp_path):
    path = tmp_path / "manifest"
    path.touch()
    apply(tmp_path, dict(file="manifest", delete_file=True))
    assert not path.exists()
    assert selection(["tests/a.py::test_a01_files"]) == ("tests/a.py::test_a01_files",)


def test_invalid_mutation_never_starts_pytest(tmp_path):
    (tmp_path / "manifest").write_text("nothing matches")
    result = trial(mutant(), ["no-such-pytest"], tmp_path)
    assert result["status"] == "INVALID"
    assert "exactly one match, saw 0" in result["detail"]


def test_baseline_runs_each_selection_once(tmp_path):
    from run import baseline

    log = tmp_path / "calls"
    program = ("import sys,pathlib; "
               f"p=pathlib.Path({str(log)!r}); "
               "p.open('a').write(str(sys.argv[1:])+'\\n'); "
               "sys.exit(int('a01' in sys.argv))")
    group = [mutant(), mutant(), dict(mutant(), tests="-k a01")]
    with pytest.raises(ValueError, match="baseline is red.*a01"):
        baseline(group, [sys.executable, "-c", program])
    assert log.read_text().splitlines() == ["['-k', 'a04']", "['-k', 'a01']"]


def test_kill_for_another_reason_is_not_a_kill():
    assert status(1, "E AssertionError: terraform plan failed", "AMI .* default") == "MISKILLED"
    assert status(1, "E AssertionError: AMI variable has no default", "AMI .* default") == "KILLED"
    assert status(0, "", "anything") == "SURVIVED"
