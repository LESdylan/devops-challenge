import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from matrix import unknown_tests, verdict


def test_one_failing_test_fails_the_requirement():
    assert verdict(["a01", "a02"], {"a01": "pass", "a02": "fail"}) == "FAILED"


def test_a_skipped_or_absent_test_is_not_a_verification():
    assert verdict(["a01", "a02"], {"a01": "pass", "a02": "skip"}) == "not run here"
    assert verdict(["a01"], {}) == "not run here"


def test_all_passing_verifies():
    assert verdict(["a01"], {"a01": "pass"}) == "verified"


def test_requirement_without_tests_is_marked_as_such():
    assert verdict([], {}) == "not applicable"


def test_a_typo_in_a_test_id_is_caught():
    assert unknown_tests([{"tests": ["a01", "zz9"]}], {"a01": "required"}) == ["zz9"]
