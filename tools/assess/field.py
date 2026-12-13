"""The challenge's own checks, replayed on every upstream submission.

For each pull request on the upstream repository: does the image build (a20),
are the manifests schema-valid as the app workflow checks them (a14), and does
the submission's own Terraform workflow pass on its own module (c01).

    field.py run --shard 2/6 --out DIR     one share of the pull requests
    field.py report DIR                    one table from every share's results

`run` builds strangers' Dockerfiles and deletes images and caches as it goes
to stay within a runner's disk. It refuses to run outside CI for that reason.
"""
import argparse
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
UPSTREAM = "https://github.com/atomityhq/devops-challenge.git"
CHECKS = {
    "a20": "image builds (`intern-task-app ci`)",
    "a14": "manifests are schema-valid (`intern-task-app ci`)",
    "c01": "its own Terraform workflow passes on its own module",
}
MISSING = re.compile(r"file is missing|Expected manifests in|Expected Terraform configuration in")
PLUGINS = ROOT / ".cache" / "terraform-plugins"
PLUGIN_BUDGET = 3 * 2**30


def compare_checkout():
    """The scoreboard's own fetch, so both read a pull request the same way."""
    sys.path.insert(0, str(ROOT / "tools" / "compare"))
    spec = importlib.util.spec_from_file_location("compare_run", ROOT / "tools" / "compare" / "run.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.checkout


def pull_requests(upstream):
    refs = subprocess.run(["git", "ls-remote", upstream, "refs/pull/*/head"],
                          capture_output=True, text=True, check=True).stdout
    return sorted(int(line.split("/")[2]) for line in refs.splitlines())


def share(numbers, shard):
    index, count = (int(part) for part in shard.split("/"))
    if not 1 <= index <= count:
        raise ValueError("shard must be i/n with 1 <= i <= n, saw %r" % shard)
    return numbers[index - 1::count]


def docker(*args):
    subprocess.run(["docker", *args], capture_output=True)


def free_disk():
    for kind in ("ps -aq", "images -q"):
        ids = subprocess.run(["docker", *kind.split(), "--filter", "label=itt.owner=tests"],
                             capture_output=True, text=True).stdout.split()
        if ids:
            docker("rm" if kind.startswith("ps") else "rmi", "-f", *ids)
    docker("builder", "prune", "-af")
    if shutil.disk_usage("/").free < 6 * 2**30:
        docker("image", "prune", "-af")
    if PLUGINS.is_dir() and sum(p.stat().st_size for p in PLUGINS.rglob("*") if p.is_file()) > PLUGIN_BUDGET:
        shutil.rmtree(PLUGINS, ignore_errors=True)


def assess(number, checkout, out):
    tree = checkout(number, UPSTREAM)
    env = dict(os.environ, SUBJECT_ROOT=str(tree), SUBJECT_NAME="pr-%d" % number,
               TF_PLATFORM="linux/amd64", REPORT_DIR=str(out / "reports"))
    subprocess.run([sys.executable, "-m", "pytest", "tests", "-k", " or ".join(CHECKS), "-q", "--tb=line",
                    "-p", "no:cacheprovider", "--junitxml=%s" % (out / ("pr-%d.xml" % number))],
                   cwd=ROOT, env=env, capture_output=True)
    subprocess.run(["chmod", "-R", "u+w", str(tree)], capture_output=True)
    shutil.rmtree(tree, ignore_errors=True)
    free_disk()


def run(args):
    if not os.environ.get("CI"):
        sys.exit("field.py run deletes Docker images and caches; it runs on CI runners only")
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    checkout = compare_checkout()
    numbers = share(pull_requests(UPSTREAM), args.shard)
    for position, number in enumerate(numbers, 1):
        print("[%d/%d] pr-%d" % (position, len(numbers), number), flush=True)
        try:
            assess(number, checkout, out)
        except Exception as exc:  # one broken pull request must not end the sweep
            print("pr-%d not assessed: %s" % (number, exc), flush=True)


def verdicts(path):
    """{check: (status, message)} from one pull request's JUnit file."""
    found = {}
    for case in ET.parse(path).iter("testcase"):
        check = next((c for c in CHECKS if "test_%s_" % c in case.get("name", "")), None)
        if not check:
            continue
        status, message = "pass", ""
        for tag in ("failure", "error", "skipped"):
            node = case.find(tag)
            if node is not None:
                status = "skip" if tag == "skipped" else "fail"
                message = node.get("message") or (node.text or "")
                break
        if status == "fail" and MISSING.search(message):
            status = "missing"
        found[check] = (status, message)
    return found


def first_line(message):
    text = re.sub(r"\x1b\[[0-9;]*m|#x1B\[[0-9;]*m", "", message)
    match = re.search(r"Clean checkout: ([^:]+?) exited", text)
    return match.group(1) if match else text.strip().splitlines()[0][:60] if text.strip() else "no message"


def summarise(results):
    rows = []
    for check, label in CHECKS.items():
        seen = [r[check] for r in results.values() if check in r]
        counts = Counter(status for status, _ in seen)
        failed = Counter(first_line(message) for status, message in seen if status == "fail")
        rows.append({"check": check, "label": label, "pass": counts["pass"], "fail": counts["fail"],
                     "missing": counts["missing"], "skip": counts["skip"], "failed_on": dict(failed)})
    return rows


def report(args):
    results = {}
    for path in sorted(Path(args.dir).rglob("pr-*.xml")):
        results[int(path.stem[3:])] = verdicts(path)
    rows = summarise(results)
    lines = ["# The challenge's own checks, on every submission", "",
             "%d pull requests replayed on a GitHub runner. A submission without the files a check "
             "needs is counted apart, not as a failure." % len(results), "",
             "| Check | Pass | Fail | Of those that have the files | Missing the files | Failed on |",
             "| --- | --- | --- | --- | --- | --- |"]
    for row in rows:
        present = row["pass"] + row["fail"]
        failed = ", ".join("%s %d" % item for item in sorted(row["failed_on"].items(), key=lambda i: -i[1]))
        lines.append("| %s | %d | %d | %d | %d | %s |" % (row["label"], row["pass"], row["fail"], present,
                                                           row["missing"], failed or "none"))
    Path(args.dir, "field.md").write_text("\n".join(lines) + "\n")
    Path(args.dir, "field.json").write_text(json.dumps(
        {"rows": rows, "results": {n: {c: s for c, (s, _) in r.items()} for n, r in results.items()}},
        indent=2, sort_keys=True) + "\n")
    print("\n".join(lines))


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    sweep = commands.add_parser("run")
    sweep.add_argument("--shard", default="1/1")
    sweep.add_argument("--out", default=str(ROOT / ".report" / "field"))
    table = commands.add_parser("report")
    table.add_argument("dir", nargs="?", default=str(ROOT / ".report" / "field"))
    args = parser.parse_args()
    (run if args.command == "run" else report)(args)


if __name__ == "__main__":
    main()
