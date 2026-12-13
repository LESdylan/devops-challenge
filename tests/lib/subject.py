"""The solution under test. Ours by default, anyone's via SUBJECT_ROOT."""
import os
import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
CACHE_DIR = Path(os.environ.get("CACHE_DIR", REPO_ROOT / ".cache"))
REPORT_DIR = Path(os.environ.get("REPORT_DIR", REPO_ROOT / ".report"))


class Subject:
    def __init__(self, root=None, name=None):
        self.root = Path(root or os.environ.get("SUBJECT_ROOT") or REPO_ROOT).resolve()
        self.name = name or os.environ.get("SUBJECT_NAME") or "ours"
        self.slug = re.sub(r"[^a-z0-9]+", "-", self.name.lower()).strip("-")
        # A mutant is our solution with one defect, so the tests that pin our design apply to it.
        self.is_ours = self.name == "ours" or self.name.startswith("mutant-")
        self.app_dir = self.root / "intern-task-app"
        self.dockerfile = self.app_dir / "Dockerfile"
        self.k8s_dir = self.app_dir / "k8s"
        self.tf_dir = self.root / "intern-task-terraform" / "terraform"
        self.tf_workflow = self.root / ".github" / "workflows" / "intern-task-terraform-ci.yml"
        self.image = "intern-task-app:local"
        self.report_dir = REPORT_DIR / self.slug

    def __repr__(self):
        return "<Subject %s at %s>" % (self.name, self.root)
