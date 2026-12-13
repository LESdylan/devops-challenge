"""Is every demand of the challenge met, according to the tests and not to us?

Reads requirements.yaml and the JUnit reports of one subject, and writes a
table: requirement, the tests that verify it, what those tests said.
"""
import argparse
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools/compare"))

from report import outcomes, read_tiers, table  # noqa: E402

SOURCES = {"app": "app README", "terraform": "Terraform README", "review": "review of #69",
           "history": "upstream history"}


def verdict(tests, seen):
    states = [seen.get(test, "missing") for test in tests]
    if not tests:
        return "not applicable"
    if "fail" in states:
        return "FAILED"
    return "verified" if set(states) == {"pass"} else "not run here"


def rows(requirements, seen):
    for item in requirements:
        state = verdict(item["tests"], seen)
        shown = ", ".join("%s %s" % (test, seen.get(test, "missing")) for test in item["tests"]) or "none"
        text = item["text"] + (" *%s*" % item["note"] if item.get("note") else "")
        yield [item["id"], SOURCES[item["source"]], text, shown, state]


def unknown_tests(requirements, tiers):
    return sorted({test for item in requirements for test in item["tests"]} - set(tiers))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--subject", default="ours")
    parser.add_argument("--strict", action="store_true", help="a requirement not verified here is an error")
    args = parser.parse_args()
    requirements = yaml.safe_load(Path(__file__).with_name("requirements.yaml").read_text())
    tiers = read_tiers(ROOT / "tests/SPEC.md")
    strangers = unknown_tests(requirements, tiers)
    if strangers:
        sys.exit("requirements.yaml names tests that SPEC.md does not define: %s" % strangers)
    body = list(rows(requirements, outcomes(ROOT / ".report" / args.subject, tiers)))
    counts = {state: sum(row[-1] == state for row in body) for state in
              ("verified", "not run here", "FAILED", "not applicable")}
    summary = ", ".join("%d %s" % (n, state) for state, n in counts.items() if n)
    text = "# Requirements, traced to tests\n\nSubject: `%s`. %s.\n\n%s\n" % (
        args.subject, summary, table(["Id", "Source", "Asked", "Tests and their result", "Verdict"], body))
    (ROOT / ".report" / ("traceability-%s.md" % args.subject)).write_text(text)
    print(summary)
    for row in body:
        if row[-1] in ("FAILED", "not run here"):
            print("  %s %s: %s" % (row[-1], row[0], row[3]))
    return int(bool(counts["FAILED"] or (args.strict and counts["not run here"])))


if __name__ == "__main__":
    sys.exit(main())
