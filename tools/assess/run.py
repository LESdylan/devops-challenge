"""Run the challenge's own two CI workflows, step by step, as GitHub would.

Not our tests: the maintainers' assessment. Each `run:` step of
intern-task-app-ci.yml and intern-task-terraform-ci.yml is executed with
`bash -e` from its working directory. Meant for an ubuntu-latest runner,
where `uses:` steps (checkout, setup-terraform) are already satisfied; one
step installs a Linux binary with sudo, so it is not for a laptop.
"""
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests"))

from lib import workflow as wf  # noqa: E402

WORKFLOWS = ["intern-task-app-ci.yml", "intern-task-terraform-ci.yml"]


def execute(step, tree):
    env = dict(os.environ, **{key: str(value) for key, value in step.env.items()})
    return subprocess.run(["bash", "-e", "-c", step.script], cwd=tree / step.cwd, env=env).returncode


def assess(tree, name):
    """Stop at the first failing step, as a workflow job does."""
    print("== %s" % name, flush=True)
    for step in wf.run_steps(wf.load(tree / ".github/workflows" / name)):
        code = execute(step, tree)
        print("%-4s %s  (in %s)" % ("ok" if code == 0 else "FAIL", step.name, step.cwd), flush=True)
        if code:
            return False
    return True


def main():
    tree = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else ROOT
    verdicts = [assess(tree, name) for name in WORKFLOWS]
    return int(not all(verdicts))


if __name__ == "__main__":
    sys.exit(main())
