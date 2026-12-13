import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[2]
IGNORE = shutil.ignore_patterns(".git", ".cache", ".report", ".venv", "__pycache__")
PYTEST = [str(ROOT / ".venv/bin/python"), "-m", "pytest"]


def selection(tests):
    if isinstance(tests, str):
        expression = tests.removeprefix("-k ").strip()
        if expression:
            return ("-k", expression)
    if isinstance(tests, list) and tests and all(isinstance(t, str) and t.startswith("tests/") for t in tests):
        return tuple(tests)
    raise ValueError(f"Expected pytest node ids or a -k expression, saw {tests!r}")


def apply(tree, mutant):
    path = tree / mutant["file"]
    if path.is_symlink() or not path.resolve().is_relative_to(tree.resolve()) or not path.is_file():
        raise ValueError(f"Expected a regular file inside the copy: {mutant['file']}")
    if mutant.get("delete_file") is True:
        path.unlink()
        return
    pattern = re.compile(mutant["find"], re.MULTILINE)
    source = path.read_text()
    count = sum(1 for _ in pattern.finditer(source))
    if count != 1:
        raise ValueError(f"{mutant['file']}: expected exactly one match, saw {count}")
    path.write_text(pattern.sub(mutant["replace"], source))


def pytest_run(command, args, tree, name, report):
    env = dict(os.environ, SUBJECT_ROOT=str(tree), SUBJECT_NAME=name, REPORT_DIR=str(report))
    return subprocess.run([*command, *args], cwd=ROOT, env=env, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, text=True)


def status(code, output="", expect=None):
    """A mutant killed by an unrelated failure proves nothing about the test meant to catch it."""
    if code == 1 and expect and not re.search(expect, output):
        return "MISKILLED"
    return {0: "SURVIVED", 1: "KILLED"}.get(code, "ERROR")


def trial(mutant, command=PYTEST, source=ROOT):
    start = time.monotonic()
    with tempfile.TemporaryDirectory() as temp:
        tree = Path(temp) / "tree"
        shutil.copytree(source, tree, symlinks=True, ignore=IGNORE)
        try:
            apply(tree, mutant)
        except (KeyError, ValueError, TypeError, OSError, re.error, IndexError) as exc:
            outcome, detail = "INVALID", str(exc)
        else:
            proc = pytest_run(command, selection(mutant["tests"]), tree, "mutant-" + mutant["id"],
                              Path(temp) / "report")
            outcome, detail = status(proc.returncode, proc.stdout, mutant.get("expect")), proc.stdout
    return dict(id=mutant["id"], status=outcome, seconds=round(time.monotonic() - start, 2),
                why=mutant["why"], detail=detail)


def baseline(mutants, command=PYTEST):
    with tempfile.TemporaryDirectory() as temp:
        for args in dict.fromkeys(selection(m["tests"]) for m in mutants):
            proc = pytest_run(command, args, ROOT, "ours", Path(temp))
            if proc.returncode:
                raise ValueError(f"baseline is red for {list(args)}:\n{proc.stdout}")


def publish(rows):
    killed = sum(row["status"] == "KILLED" for row in rows)
    valid = sum(row["status"] in ("KILLED", "SURVIVED") for row in rows)
    score = killed / valid if valid else None
    print(f"{'id':24} {'status':10} {'seconds':>7}  why")
    for row in rows:
        print("{id:24} {status:10} {seconds:7.2f}  {why}".format(**row))
        if row["status"] in ("ERROR", "INVALID", "MISKILLED"):
            print(row["detail"])
    percentage = f"{score:.1%}" if valid else "no valid trials"
    print(f"Mutation score {killed}/{valid} ({percentage})")
    path = ROOT / ".report/mutation.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(dict(score=score, mutants=rows), indent=2) + "\n")
    return int(killed != len(rows))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("ids", nargs="*")
    parser.add_argument("--jobs", type=int, default=1)
    parser.add_argument("--list", action="store_true")
    args = parser.parse_args()
    mutants = yaml.safe_load(Path(__file__).with_name("mutants.yaml").read_text())
    ids = [m["id"] for m in mutants]
    if len(set(ids)) != len(ids) or set(args.ids) - set(ids) or args.jobs < 1:
        parser.error("Expected unique known mutant ids and a positive job count")
    chosen = [m for m in mutants if not args.ids or m["id"] in args.ids]
    if args.list:
        for m in chosen:
            print(m["id"], m["why"])
        return 0
    try:
        baseline(chosen)
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 1
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        return publish(list(pool.map(trial, chosen)))


if __name__ == "__main__":
    sys.exit(main())
