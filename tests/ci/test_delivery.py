"""What was tested must be what is committed."""
import pytest

from lib.sh import run

DELIVERABLES = ["intern-task-app", "intern-task-terraform", ".github/workflows/intern-task-terraform-ci.yml"]


@pytest.mark.contract
@pytest.mark.excellence
@pytest.mark.static
def test_d01_deliverables_are_committed(subject):
    if not (subject.root / ".git").exists():
        pytest.skip("Not a git checkout")
    result = run(["git", "-C", subject.root, "status", "--porcelain", "--ignored", "--", *DELIVERABLES], check=True)
    assert not result.stdout.strip(), (
        "The suites read the working tree, so these files were tested but would not ship "
        "(untracked, ignored or uncommitted):\n" + result.stdout)
