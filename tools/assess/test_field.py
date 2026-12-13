import argparse

import pytest

import field

JUNIT = """<testsuites><testsuite>
<testcase classname="tests.app.test_image" name="test_a20_image_builds"/>
<testcase classname="tests.app.test_manifests" name="test_a14_schema_valid_as_the_challenge_ci_checks">
  <failure message="AssertionError: Expected manifests in /x/k8s">trace</failure></testcase>
<testcase classname="tests.ci.test_pipeline" name="test_c01_clean_module_passes">
  <failure message="AssertionError: Clean checkout: Plan Terraform exited 1: #x1B[31m boom">trace</failure></testcase>
<testcase classname="tests.ci.test_pipeline" name="test_c02_rejects_undeclared_resource"/>
</testsuite></testsuites>"""


def test_shards_cover_every_pull_request_once():
    numbers = list(range(1, 168))
    shares = [field.share(numbers, "%d/6" % i) for i in range(1, 7)]
    assert sorted(n for s in shares for n in s) == numbers


def test_shard_out_of_range_is_refused():
    with pytest.raises(ValueError):
        field.share([1, 2], "7/6")


def test_missing_files_are_not_failures(tmp_path):
    path = tmp_path / "pr-7.xml"
    path.write_text(JUNIT)
    seen = field.verdicts(path)
    assert set(seen) == {"a20", "a14", "c01"}
    assert [seen[c][0] for c in ("a20", "a14", "c01")] == ["pass", "missing", "fail"]


def test_report_names_the_failing_step(tmp_path):
    (tmp_path / "pr-7.xml").write_text(JUNIT)
    field.report(argparse.Namespace(dir=str(tmp_path)))
    table = (tmp_path / "field.md").read_text()
    assert "1 pull requests replayed" in table
    assert "| its own Terraform workflow passes on its own module | 0 | 1 | 1 | 0 | Plan Terraform 1 |" in table


def test_run_refuses_outside_ci(monkeypatch, tmp_path):
    monkeypatch.delenv("CI", raising=False)
    with pytest.raises(SystemExit):
        field.run(argparse.Namespace(out=str(tmp_path), shard="1/1"))
