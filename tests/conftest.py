"""Fixtures shared by every suite. Suite-specific ones live next to the tests."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from lib.metrics import Metrics  # noqa: E402
from lib.subject import Subject  # noqa: E402


@pytest.fixture(scope="session")
def subject():
    return Subject()


@pytest.fixture(scope="session")
def metrics(subject):
    return Metrics(subject.report_dir / "metrics.json")


def pytest_collection_modifyitems(config, items):
    if Subject().is_ours:
        return
    skip = pytest.mark.skip(reason="pins our own design, not a rule of the challenge")
    for item in items:
        if "contract" in item.keywords:
            item.add_marker(skip)
