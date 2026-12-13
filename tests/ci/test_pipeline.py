import re
import shutil
import tempfile
from functools import lru_cache
from pathlib import Path

import pytest

from lib import workflow as wf
from lib.sh import run


INVALID = 'output "itt_probe" {\n  value = terraform_data.itt_undeclared.id\n}\n'
UNFORMATTED = 'output "itt_probe" {\nvalue="itt"\n}\n'


@pytest.fixture(scope="session")
def workflow(subject):
    @lru_cache(maxsize=1)
    def read():
        return wf.load(wf.workflow_file(subject))
    return read


@pytest.fixture
def workspace(tmp_path, subject):
    with tempfile.TemporaryDirectory(prefix=subject.slug + "-", dir=tmp_path) as directory:
        yield Path(directory)


@pytest.mark.required
@pytest.mark.terraform
def test_c01_clean_module_passes(subject, workspace):
    tree = wf.module_copy(subject, workspace)
    for step in wf.replay(wf.workflow_file(subject), tree):
        assert step.returncode == 0, f"Clean checkout: {step.name} exited {step.returncode}:\n{step.output}"


@pytest.mark.required
@pytest.mark.terraform
def test_c02_rejects_undeclared_resource(subject, workspace):
    wf.assert_rejects(subject, workspace, INVALID, "itt_undeclared")


@pytest.mark.required
@pytest.mark.terraform
def test_c03_rejects_unformatted_module(subject, workspace):
    wf.assert_rejects(subject, workspace, UNFORMATTED, "itt_ci_probe.tf")


@pytest.mark.required
@pytest.mark.static
def test_c04_initializes_before_validation(workflow):
    initialized = set()
    validated = False
    for step in wf.run_steps(workflow()):
        for command in wf.commands(step.script):
            if command[0] == "init":
                initialized.add(step.job)
            if command[0] == "validate":
                assert step.job in initialized, f"{step.name}: validate needs an earlier init in job {step.job}"
                validated = True
    assert validated, "Expected terraform validate after init, found no validate command"


@pytest.mark.excellence
@pytest.mark.static
def test_c05_workflow_triggers_itself(subject, workflow):
    wf.assert_triggers(workflow(), [subject.tf_workflow.relative_to(subject.root).as_posix()])


@pytest.mark.excellence
@pytest.mark.static
def test_c06_app_changes_trigger_ci(subject, workflow):
    wf.assert_triggers(workflow(), wf.app_inputs(subject.tf_dir))


@pytest.mark.contract
@pytest.mark.excellence
@pytest.mark.static
def test_c07_only_checks_format_and_validity(workflow):
    commands = {cmd[0] for step in wf.run_steps(workflow()) for cmd in wf.commands(step.script)}
    assert {"fmt", "validate"} <= commands <= {"init", "fmt", "validate"}, (
        f"Expected Terraform fmt and validate with optional init. Found {sorted(commands)}")


@pytest.mark.excellence
@pytest.mark.static
def test_c08_token_has_minimal_permissions(workflow):
    for name, job in wf.jobs(workflow()):
        permissions = job.get("permissions", workflow().get("permissions"))
        assert isinstance(permissions, dict) and all(
            access == "none" or (scope, access) == ("contents", "read")
            for scope, access in permissions.items()
        ), f"Job {name} must explicitly grant at most contents: read. Saw {permissions!r}"


@pytest.mark.excellence
@pytest.mark.static
def test_c09_actions_pinned_by_commit(workflow):
    for name, job in wf.jobs(workflow()):
        refs = [job["uses"]] if "uses" in job else [s["uses"] for s in wf.steps(job) if "uses" in s]
        for ref in refs:
            if isinstance(ref, str) and ref.startswith("./"):
                continue
            assert isinstance(ref, str) and re.search(r"@[a-fA-F0-9]{40}$", ref), (
                f"Job {name}: expected an immutable action commit, saw {ref!r}")


@pytest.mark.excellence
@pytest.mark.static
def test_c10_actionlint_clean(subject, tmp_path):
    path = wf.workflow_file(subject)
    if not shutil.which("actionlint"):
        pytest.skip("actionlint is unavailable")
    result = run(["actionlint", "-no-color", "-"], cwd=tmp_path, stdin=path.read_text())
    assert result.ok and not result.output.strip(), f"Expected clean actionlint output:\n{result.output}"


@pytest.mark.required
@pytest.mark.terraform
def test_original_workflow_accepts_broken_module(workspace, subject):
    tree = workspace / subject.slug
    module = tree / "intern-task-terraform/terraform"
    module.mkdir(parents=True)
    (module / "main.tf").write_text('variable "valid" {\n  default = true\n}\n')
    (module / "invalid.tf").write_text(INVALID)
    records = wf.replay(Path(__file__).with_name("original.yml"), tree)
    assert all(step.returncode == 0 for step in records), f"Broken upstream control changed: {records}"


@pytest.mark.excellence
@pytest.mark.static
def test_c11_init_needs_no_backend(workflow):
    inits = [cmd for step in wf.run_steps(workflow()) for cmd in wf.commands(step.script) if cmd[0] == "init"]
    assert inits and all("-backend=false" in cmd for cmd in inits), (
        f"Expected init with -backend=false, so CI never reaches for a backend or its credentials. Saw {inits}")
