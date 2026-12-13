import argparse
import os
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

from report import ROOT, write


CACHE = ROOT / ".cache"
SUITES = ("static", "image", "cluster", "terraform", "vm")


def materialize(archive, dest):
    for member in archive:
        path = dest / member.name
        if not path.resolve().is_relative_to(dest) or path.is_symlink():
            raise ValueError(f"Unsafe archive path {member.name!r}")
        if member.isdir():
            path.mkdir(parents=True, exist_ok=True)
        elif member.isfile():
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as output, archive.extractfile(member) as source:
                shutil.copyfileobj(source, output)
            path.chmod(stat.S_IMODE(member.mode) & 0o777)
        elif member.issym() and not os.path.isabs(member.linkname):
            target = (path.parent / member.linkname).resolve()
            if not target.is_relative_to(dest):
                raise ValueError(f"Archive symlink escapes checkout: {member.name}")
            path.symlink_to(member.linkname)
        else:
            raise ValueError(f"Unsupported archive entry {member.name}")


def checkout(number, upstream):
    dest = CACHE / "subjects" / f"pr-{number}"
    if dest.is_dir():
        return dest
    bare = CACHE / "upstream.git"
    git = ["git", "--git-dir", str(bare)]
    if not bare.is_dir():
        subprocess.run(["git", "init", "--quiet", "--bare", str(bare)], check=True)
    subprocess.run([*git, "fetch", "--depth", "1", "--", upstream, f"pull/{number}/head"], check=True)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as temp:
        tree = Path(temp) / "tree"
        tree.mkdir()
        with tempfile.TemporaryFile() as data:
            subprocess.run([*git, "archive", "FETCH_HEAD"], stdout=data, check=True)
            data.seek(0)
            with tarfile.open(fileobj=data) as archive:
                materialize(archive, tree)
        tree.rename(dest)
    return dest


def grade(suites, name, tree):
    """Failing tests are the result being measured, so make's exit code is not an error here."""
    env = dict(os.environ)
    if name != "ours":
        # Another candidate's failures are its verdicts: one line each, no traceback.
        env["PYTEST_ADDOPTS"] = (env.get("PYTEST_ADDOPTS", "") + " -q --tb=no -rf").strip()
        print(f"\n==== grading {name}: a failure below is a gap in that submission, recorded, "
              f"not an error of this job ====", flush=True)
    for suite in suites:
        subprocess.run(["make", "--no-print-directory", suite, f"SUBJECT_ROOT={tree}", f"SUBJECT_NAME={name}"],
                       cwd=ROOT, env=env)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--upstream", required=True)
    parser.add_argument("--suites", default=",".join(SUITES))
    parser.add_argument("prs", nargs="+", type=int)
    args = parser.parse_args()
    suites = args.suites.split(",")
    if set(suites) - set(SUITES) or min(args.prs) < 1:
        parser.error("Expected known suites and positive PR numbers")
    grade(suites, "ours", ROOT)
    broken = False
    for number in dict.fromkeys(args.prs):
        try:
            grade(suites, f"pr-{number}", checkout(number, args.upstream))
        except (ValueError, OSError, subprocess.SubprocessError, tarfile.TarError) as exc:
            print(f"pr-{number}: {exc}", file=sys.stderr)
            broken = True
    behind = write()["behind"]
    for test, subjects in behind.items():
        print(f"behind on {test}: passed by {', '.join(subjects)}", file=sys.stderr)
    return int(broken or bool(behind))


if __name__ == "__main__":
    sys.exit(main())
