import os
import re
import shlex
import shutil
import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

import yaml

from .sh import run
from .subject import CACHE_DIR, Subject


class WorkflowError(ValueError):
    pass


def mapping(value, location):
    if not isinstance(value, dict):
        raise WorkflowError(f"Expected a mapping at {location}, found {value!r}")
    return value


def load(path):
    try:
        workflow = mapping(yaml.safe_load(path.read_text()), str(path))
    except (OSError, UnicodeError, yaml.YAMLError) as exc:
        raise WorkflowError(f"Cannot read workflow {path}: {exc}") from exc
    if True in workflow:
        workflow["on"] = workflow.pop(True)
    return workflow


def jobs(workflow):
    result = mapping(workflow.get("jobs"), "jobs")
    if not result:
        raise WorkflowError("Expected at least one CI job")
    return [(name, mapping(job, f"jobs.{name}")) for name, job in result.items()]


def steps(job):
    result = job.get("steps")
    if not isinstance(result, list) or not result:
        raise WorkflowError("Expected a job with a nonempty steps list")
    return [mapping(step, "steps[]") for step in result]


def directory(level):
    defaults = mapping(level.get("defaults", {}), "defaults")
    return mapping(defaults.get("run", {}), "defaults.run").get("working-directory")


@dataclass
class Step:
    job: str
    name: str
    script: str
    cwd: str
    env: dict


def run_steps(workflow):
    for name, job in jobs(workflow):
        for step in steps(job):
            if "uses" in step:
                continue
            script = step.get("run")
            if not isinstance(script, str) or not script.strip():
                raise WorkflowError(f"Expected a run command in job {name}, saw {step!r}")
            cwd = step.get("working-directory", directory(job) or directory(workflow) or ".")
            env = {}
            for level in (workflow, job, step):
                env.update(mapping(level.get("env", {}), "env"))
            yield Step(name, step.get("name", script.splitlines()[0]), script, cwd, env)


def shell_step(step):
    if "${{" in step.script:
        raise WorkflowError(f"{step.name}: cannot replay a GitHub expression inside run")
    if not isinstance(step.cwd, str) or "${{" in step.cwd:
        raise WorkflowError(f"{step.name}: unsupported working directory {step.cwd!r}")
    exports = []
    for key, value in step.env.items():
        if not re.fullmatch(r"[a-zA-Z_][a-zA-Z_0-9]*", str(key)) or "${{" in str(value):
            raise WorkflowError(f"{step.name}: cannot replay environment entry {key!r}")
        literal = str(value).lower() if isinstance(value, bool) else str(value)
        exports.append(f"export {key}={shlex.quote(literal)}")
    cwd = shlex.quote(str(PurePosixPath("/w") / step.cwd))
    return "\n".join(["set -e", *exports, f"cd {cwd}", "exec sh -e -c " + shlex.quote(step.script)])


def replay_script(items, marker):
    lines = ["exec 2>&1"]
    for step in items:
        lines.extend(["(", shell_step(step), ")", "rc=$?",
                      f"printf '\\n{marker}%s\\n' \"$rc\"", '[ "$rc" -eq 0 ] || exit 0'])
    return "\n".join(lines)


@dataclass
class StepResult:
    name: str
    returncode: int
    output: str


def results(items, output, marker):
    parts = re.split(r"\n" + re.escape(marker) + r"(\d+)\n", output)
    records = [StepResult(step.name, int(code), log)
               for step, log, code in zip(items, parts[::2], parts[1::2])]
    if not records or parts[-1] or (records[-1].returncode == 0 and len(records) != len(items)):
        raise WorkflowError(f"Incomplete replay output:\n{output[-3000:]}")
    return records


def container_run(tree, script, cached):
    name = f"itt-{Subject().slug}-{uuid.uuid4().hex}"
    cache = CACHE_DIR / "terraform-plugins"
    cache.mkdir(parents=True, exist_ok=True)
    cmd = ["docker", "run", "--rm", "--name", name, "--entrypoint", "sh",
           "--label", "itt.owner=tests", "-v", f"{tree.resolve()}:/w", "-v", f"{cache.resolve()}:/plugins",
           # As the caller, not root: on Linux the files it writes must stay removable.
           "--user", f"{os.getuid()}:{os.getgid()}", "-e", "HOME=/tmp"]
    if cached:
        cmd.extend(["-e", "TF_PLUGIN_CACHE_DIR=/plugins", "-e", "TF_PLUGIN_CACHE_MAY_BREAK_DEPENDENCY_LOCK_FILE=1"])
    if os.environ.get("TF_PLATFORM"):
        cmd.extend(["--platform", os.environ["TF_PLATFORM"]])
    try:
        result = run([*cmd, "hashicorp/terraform:1.12.0", "-c", script])
        if not result.ok:
            raise WorkflowError(f"Docker replay exited {result.returncode}:\n{result.output[-4000:]}")
        return result.stdout
    except FileNotFoundError as exc:
        raise WorkflowError("Docker CLI is required for workflow replay") from exc
    finally:
        if shutil.which("docker"):
            run(["docker", "rm", "-f", name], timeout=30)


def copy_tree(source, target):
    shutil.copytree(source, target, symlinks=True, ignore=shutil.ignore_patterns(
        ".git", ".cache", ".report", ".venv", "__pycache__", ".pytest_cache", ".terraform"))


def replay(workflow_path, tree):
    items = list(run_steps(load(workflow_path)))
    if not items:
        raise WorkflowError("Expected at least one run step to replay")
    marker = uuid.uuid4().hex
    script = replay_script(items, marker)
    for cached in (True, False):
        with tempfile.TemporaryDirectory(prefix=tree.name + '-', dir=tree.parent) as temp:
            workspace = Path(temp) / "tree"
            copy_tree(tree, workspace)
            output = container_run(workspace, script, cached)
        records = results(items, output, marker)
        if not cached or not cache_mismatch(records[-1]):
            return records


def cache_mismatch(record):
    """A lock file made on another platform rejects the shared plugin cache, at init or later."""
    message = " ".join(re.sub(r"\x1b\[[0-9;]*m|│", " ", record.output).split())
    return record.returncode != 0 and re.search(r"(doesn't|does not) match any of the checksums", message)


def commands(script):
    for line in script.replace("\\\n", " ").splitlines():
        lexer = shlex.shlex(line, posix=True, punctuation_chars=";&|")
        lexer.whitespace_split = True
        words = []
        try:
            tokens = list(lexer)
        except ValueError as exc:
            raise WorkflowError(f"Cannot inspect shell command {line!r}: {exc}") from exc
        for token in [*tokens, ";"]:
            if re.fullmatch(r"[;&|]+", token):
                while words and ("=" in words[0] or words[0] in ("env", "command", "exec", "then", "if")):
                    words.pop(0)
                if words and os.path.basename(words[0]) == "terraform":
                    args = [word for word in words[1:] if not word.startswith("-chdir=")]
                    if args:
                        yield args
                words = []
            else:
                words.append(token)


def app_inputs(module):
    paths = {"intern-task-app/Dockerfile", "intern-task-app/app/app.py"}
    for path in module.glob("*.tf"):
        if not path.is_file() or not path.resolve().is_relative_to(module.parent.parent):
            raise WorkflowError(f"Expected Terraform source inside the checkout: {path}")
        for literal in re.findall(r'"[^"\n]*?(intern-task-app/[^"$\n]+)"', path.read_text()):
            if (module.parent.parent / literal).is_file():
                paths.add(literal)
    return sorted(paths)


def matches(path, patterns):
    selected = False
    for pattern in patterns:
        glob = re.escape(pattern.lstrip("!"))
        glob = glob.replace(r"\*\*/", "(?:.*/)?").replace(r"\*\*", ".*").replace(r"\*", "[^/]*")
        if re.fullmatch(glob.replace(r"\?", "[^/]"), path):
            selected = not pattern.startswith("!")
    return selected


def triggered(workflow, event, path):
    events = workflow.get("on", {})
    if isinstance(events, (list, str)):
        return event in (events if isinstance(events, list) else [events])
    events = mapping(events, "on")
    if event not in events:
        return False
    filters = mapping(events[event] or {}, event)
    for key in ("paths", "paths-ignore"):
        if key in filters and not (isinstance(filters[key], list)
                                   and all(isinstance(p, str) for p in filters[key])):
            raise WorkflowError(f"Expected a list of path patterns in {event}.{key}")
    return (matches(path, filters.get("paths", ["**"]))
            and not matches(path, filters.get("paths-ignore", [])))


def workflow_file(subject):
    path = subject.tf_workflow
    assert path.is_file() and path.resolve().is_relative_to(subject.root), (
        f"Expected a workflow file inside the checkout at {path}")
    return path


def module_copy(subject, tmp_path):
    module = subject.tf_dir
    if not any(path.is_file() for pattern in ("*.tf", "*.tf.json") for path in module.glob(pattern)):
        raise WorkflowError(f"Expected Terraform configuration in {module}. An empty module cannot exercise CI.")
    target = tmp_path / subject.slug
    copy_tree(subject.root, target)
    return target


def assert_rejects(subject, tmp_path, content, diagnostic):
    tree = module_copy(subject, tmp_path)
    module = tree / subject.tf_dir.relative_to(subject.root)
    assert module.resolve().is_relative_to(tree.resolve()), f"Module links outside the test copy: {module}"
    probe = module / "itt_ci_probe.tf"
    assert not probe.exists() and not probe.is_symlink(), f"Probe file already present: {probe}"
    probe.write_text(content)
    last = replay(workflow_file(subject), tree)[-1]
    assert last.returncode, (
        f"CI accepted {probe.name}. Last step {last.name!r} exited 0:\n{last.output}")
    if diagnostic not in last.output:
        probe.unlink()
        clean = replay(workflow_file(subject), tree)[-1]
        assert clean.returncode == 0, (
            f"CI failed even without {probe.name}. Clean step {clean.name!r} exited {clean.returncode}:"
            f"\n{clean.output}\nWith the probe, {last.name!r} exited {last.returncode}:\n{last.output}")


def assert_triggers(workflow, paths):
    missing = [(event, path) for event in ("pull_request", "push") for path in paths
               if not triggered(workflow, event, path)]
    assert not missing, f"Changes to CI inputs must trigger a run. Missing event/path pairs: {missing}"
