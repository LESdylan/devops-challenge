"""Write the state file the module's own replacement test starts from.

It is the state an apply would have left, built from a from-scratch plan by
tests/lib/seed_state.py. Run it again (make fixture) after changing what the
module creates; the test's first case fails when the fixture is stale.
"""
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests"))

from lib import terraform as tf  # noqa: E402
from lib.seed_state import seed  # noqa: E402
from lib.subject import Subject  # noqa: E402

TARGET = ROOT / tf.MODULE / "tests/fixtures/applied.tfstate.json"
VARIABLES = {"ssh_cidr": "203.0.113.7/32"}


def main():
    subject = Subject(ROOT, "ours")
    runner = tf.Runner(subject)
    with tempfile.TemporaryDirectory(dir=ROOT / ".cache") as temp:
        tree = tf.new_tree(subject, Path(temp), "fixture")
        runner.init(tree)
        plan = runner.planned(tree, VARIABLES)
        schema = runner.json(tree, ["providers", "schema", "-json"])
    TARGET.parent.mkdir(parents=True, exist_ok=True)
    TARGET.write_text(json.dumps(seed(plan, schema), indent=2, sort_keys=True) + "\n")
    print("wrote", TARGET.relative_to(ROOT))


if __name__ == "__main__":
    main()
