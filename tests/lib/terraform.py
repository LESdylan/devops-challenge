"""Filesystem and process boundary for the Terraform suite."""
import base64
import functools
import hashlib
import inspect
import json
import os
import re
import shutil
import uuid
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from lib import plan as graph, userdata
from lib.sh import run
from lib.subject import CACHE_DIR, REPO_ROOT

MODULE = Path("intern-task-terraform/terraform")
CACHE = CACHE_DIR / "terraform-plugins"
LABEL = "itt.owner=tests"
ENV = dict(AWS_ACCESS_KEY_ID="fake", AWS_SECRET_ACCESS_KEY="fake", AWS_DEFAULT_REGION="us-east-1",
           AWS_EC2_METADATA_DISABLED="true", AWS_ENDPOINT_URL="http://127.0.0.1:9")
EXCLUDE = {".git", ".cache", ".report", ".venv", "__pycache__", ".terraform"}


def case(tier, contract=False):
    """Resolve expensive fixtures during the test so missing inputs are ordinary failures."""
    def decorate(test):
        def execute(subject, request):
            source = subject.tf_dir
            assert source.is_dir() and (
                any(source.glob("*.tf")) or any(source.glob("*.tf.json"))
            ), "Expected Terraform configuration in %s, found no module to grade" % source
            args = [request.getfixturevalue(k) for k in inspect.signature(test).parameters]
            test(*args)
        functools.update_wrapper(execute, test, updated=())
        del execute.__wrapped__
        marked = pytest.mark.terraform(getattr(pytest.mark, tier)(execute))
        return pytest.mark.contract(marked) if contract else marked
    return decorate


def copy_tree(source, dest, fresh):
    def ignore(directory, names):
        excluded = EXCLUDE.intersection(names)
        if fresh:
            excluded.update({"terraform.tfstate", "terraform.tfstate.backup", "terraform.tfstate.d"}.intersection(names))
        for name in set(names) - excluded:
            path = Path(directory) / name
            if path.is_symlink():
                target = Path(os.readlink(path))
                assert not target.is_absolute() and source.resolve() in (path.parent / target).resolve().parents, (
                    "Cannot copy link outside the subject safely: %s" % path)
        return excluded
    shutil.copytree(source, dest, symlinks=True, ignore=ignore)
    return dest


def writable_path(tree, path):
    assert tree.resolve() in path.resolve().parents, "Probe path escapes its temporary copy: %s" % path
    return path


def checked(result, operation):
    assert result.ok, "%s failed (exit %d):\n%s" % (operation, result.returncode, result.output[-5000:])
    return result


def docker_available():
    if not shutil.which("docker"):
        pytest.skip("Docker CLI unavailable for isolated Terraform execution")
    result = run(["docker", "info", "--format", "{{.ServerVersion}}"], timeout=15)
    if not result.ok:
        pytest.skip("Docker daemon unavailable: %s" % result.output[-700:])


def resource_name(slug, role):
    return "itt-%s-%s-%s" % (slug[:40], role, uuid.uuid4().hex[:12])


def container(slug, options, image, args):
    name = resource_name(slug, "tf")
    try:
        return run(["docker", "run", "--rm", "--name", name, "--label", LABEL,
                    *options, image, *args])
    finally:
        # --rm handles normal exits. A CLI timeout can leave the container running.
        run(["docker", "rm", "-f", name], timeout=30)


def answer(name):
    """A believable value for a required variable, guessed from its name."""
    if re.search("ami", name, re.I):
        return "ami-0123456789abcdef0"
    return graph.CIDR if re.search("cidr|ssh|ip", name, re.I) else "intern-test"


class Runner:
    def __init__(self, subject):
        self.slug = subject.slug
        self.native = subject.root == REPO_ROOT and subject.is_ours and shutil.which("terraform")
        if not self.native:
            docker_available()
        self.image = "hashicorp/terraform:" + os.environ.get("TF_VERSION", "1.12.0")
        CACHE.mkdir(parents=True, exist_ok=True)

    def call(self, tree, args, cache=True, program="terraform", online=None):
        """Run `program` in the module. Only init, and a subject's own test script, get network access."""
        online = args[0] == "init" if online is None else online
        env = dict(ENV)
        if cache:
            env.update(TF_PLUGIN_CACHE_DIR=str(CACHE) if self.native else "/plugins",
                       TF_PLUGIN_CACHE_MAY_BREAK_DEPENDENCY_LOCK_FILE="1")
        if self.native:
            host = {k: os.environ[k] for k in ("PATH", "HOME", "TMPDIR") if k in os.environ}
            if not online:
                env.update(HTTPS_PROXY="http://127.0.0.1:9", HTTP_PROXY="http://127.0.0.1:9")
            return run([program, *args], cwd=tree / MODULE, env=dict(host, **env))
        env["HOME"] = "/tmp"
        opts = ["--user", "%d:%d" % (os.getuid(), os.getgid()), "-v", "%s:/w" % tree, "-w", "/w/" + str(MODULE),
                "--entrypoint", program]
        if cache:
            opts += ["-v", "%s:/plugins:ro" % CACHE]
        if not online:
            opts += ["--network", "none"]
        if os.environ.get("TF_PLATFORM"):
            opts += ["--platform", os.environ["TF_PLATFORM"]]
        for k, v in env.items():
            opts += ["-e", k + "=" + v]
        return container(self.slug, opts, self.image, args)

    def init(self, tree):
        args = ["init", "-backend=false", "-input=false", "-no-color"]
        result = self.call(tree, args)
        # Terraform wraps its messages, so the phrase may be split across lines.
        if not result.ok and re.search(r"checksums?|read-only file system", " ".join(result.output.split()), re.I):
            result = self.call(tree, args, cache=False)
        return checked(result, "terraform init -backend=false")

    def plan(self, tree, variables, save=True):
        args = ["plan", "-input=false", "-refresh=false", "-no-color"]
        if save:
            args.append("-out=.itt-plan")
        return self.call(tree, args + ["-var=%s=%s" % pair for pair in variables.items()])

    def discover(self, tree):
        first = self.plan(tree, {}, save=False)
        names = re.findall(r'variable\s+"([\w-]+)"\s+is not set', first.output)
        if not names:
            checked(first, "discover required Terraform variables")
        return {k: answer(k) for k in names}

    def planned(self, tree, variables):
        checked(self.plan(tree, variables), "terraform plan -refresh=false")
        return self.json(tree, ["show", "-json", ".itt-plan"])

    def json(self, tree, args):
        result = checked(self.call(tree, args), "terraform " + " ".join(args))
        try:
            return json.loads(result.stdout)
        except ValueError as exc:
            raise AssertionError("Invalid Terraform JSON: %s" % result.output[-700:]) from exc


def rendered(runner, tree, variables, plan):
    key, digest = graph.payload(plan)
    if not re.fullmatch(r"[a-f0-9]{40}", digest):
        return key, digest
    with TemporaryDirectory(prefix="itt-%s-render-" % runner.slug, dir=writable_path(tree, tree / MODULE)) as tmp:
        directory = Path(tmp)
        file = directory / "render.tftest.hcl"
        file.write_text('mock_provider "aws" {}\nrun "render" {\n  command = plan\n}\n')
        args = ["test", "-json", "-verbose", "-test-directory=" + directory.name,
                "-filter=" + directory.name + "/" + file.name]
        result = runner.call(tree, args + ["-var=%s=%s" % x for x in variables.items()])
    checked(result, "mock-provider plan to recover rendered %s" % key)
    for line in result.stdout.splitlines():
        event = json.loads(line)
        if "test_plan" in event:
            raw = graph.values(graph.instance(event["test_plan"])).get(key)
            assert raw, "Mock plan omitted %s on the EC2 instance" % key
            candidates = [raw.encode()]
            if key.endswith("_base64"):
                candidates.append(base64.b64decode(raw))
            assert any(hashlib.sha1(b).hexdigest() == digest for b in candidates), (
                "Mock-rendered %s differs from real plan digest %s" % (key, digest))
            return key, raw
    raise AssertionError("Terraform test returned no verbose test_plan: " + result.output[-1000:])


def new_tree(subject, tmp, role, source=None):
    return copy_tree(source or subject.root, tmp / resource_name(subject.slug, role), fresh=source is None)


def mutate_bootstrap(runner, tree, variables, original):
    source = writable_path(tree, tree / "intern-task-app/app/app.py")
    assert source.is_file(), "Cannot mutate missing app/app.py for the bootstrap probe"
    with source.open("a") as out:
        out.write("\n# probe\n")
    if graph.payload(runner.planned(tree, variables)) != original:
        return
    templates = [p for p in (tree / MODULE).rglob("*") if p.is_file()
                 and ".terraform" not in p.parts and p.suffix in (".tftpl", ".tpl", ".tmpl", ".sh", ".yaml", ".yml")]
    for path in templates:
        with writable_path(tree, path).open("a") as out:
            out.write("\n# probe\n")
    if graph.payload(runner.planned(tree, variables)) == original:
        pytest.skip("Bootstrap probe inconclusive: editing app.py and %s left user_data unchanged" % templates)


def lock_tracked(subject):
    path = subject.tf_dir / ".terraform.lock.hcl"
    if not path.is_file():
        return False
    if not (subject.root / ".git").exists():
        return True  # Comparison subjects can be exported Git snapshots.
    result = checked(run(["git", "-C", subject.root, "ls-tree", "HEAD", "--",
                          path.relative_to(subject.root)]), "inspect committed lock file")
    return bool(result.stdout.strip())


def shipped_test(tree):
    """How a submission tests its own no-replacement claim: a `terraform test` file or a script, with state."""
    module = tree / MODULE
    for path in sorted(module.rglob("*.tftest.hcl")):
        text = path.read_text(errors="replace")
        runs = len(re.findall(r'(?m)^\s*run\s+"', text))
        if runs >= 2 and len(re.findall(r"command\s*=\s*plan\b", text)) < runs:
            return "terraform test", None
    for path in sorted(module.rglob("*.sh")):
        relative = path.relative_to(module)
        if ({"tests", "test"} & set(relative.parts)
                and re.search(r"tfstate|-refresh=false", path.read_text(errors="replace"))):
            return "script", str(relative)
    return None


def run_shipped(runner, tree, found):
    kind, path = found
    if kind == "terraform test":
        runner.init(tree)
        return runner.call(tree, ["test", "-no-color"])
    return runner.call(tree, [path], cache=False, program="sh", online=True)


def judged(found, result):
    """Whether a failing shipped test failed by its own verdict, rather than by crashing."""
    kind, _ = found
    if "panic:" in result.output:
        return False
    return kind != "terraform test" or "Test assertion failed" in result.output


def unprotected(match):
    kept = [item for item in match[2].split(",") if item.strip() and not item.strip().startswith("user_data")]
    return match[1] + ",".join(kept) + match[3]


def sabotage(tree):
    """Take away whatever shields the instance from a user_data change, and make such a change replace it."""
    for path in (tree / MODULE).rglob("*.tf"):
        if ".terraform" in path.parts:
            continue
        text = re.sub(r"(?m)^[ \t]*user_data_replace_on_change\s*=.*\n", "", path.read_text())
        text = re.sub(r"(?m)^[ \t]*ignore_changes\s*=\s*all[ \t]*\n", "", text)
        text = re.sub(r"(ignore_changes\s*=\s*\[)([^\]]*)(\])", unprotected, text)
        text = re.sub(r'(?m)^(resource\s+"aws_instance"\s+"[^"]+"\s*\{[ \t]*\n)',
                      r"\1  user_data_replace_on_change = true\n", text)
        writable_path(tree, path).write_text(text)


def describe(change):
    return change.get("error") or "actions=%s, changed fields=%s, replace_paths=%s" % (
        change["actions"], graph.changed_fields(change), change.get("replace_paths", []))


def state_probe(runner, tree, variables, original):
    state = writable_path(tree, tree / MODULE / "terraform.tfstate")
    saved = state.read_bytes()
    state.unlink()
    try:
        mutate_bootstrap(runner, tree, variables, original)
    finally:
        writable_path(tree, state).write_bytes(saved)
    return runner.planned(tree, variables)


def change_port(tree, port):
    path = writable_path(tree, tree / "intern-task-app/Dockerfile")
    assert path.is_file(), "Cannot change the image port without the subject Dockerfile"
    path.write_text(userdata.with_image_port(path.read_text(), port))


def add_unrelated(tree, slug):
    name = resource_name(slug, "unrelated").replace("-", "_")
    path = writable_path(tree, tree / MODULE / (name + ".tf"))
    path.write_text('resource "terraform_data" "%s" { input = "unrelated" }\n' % name)


def cloud_image(subject, directory):
    docker_available()
    image = resource_name(subject.slug, "cloud-init")
    (directory / "Dockerfile").write_text(
        "FROM ubuntu:24.04\nLABEL itt.owner=tests\n"
        "RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y cloud-init\n")
    try:
        checked(run(["docker", "build", "--label", LABEL, "-t", image, directory]), "build cloud-init validator")
        yield image
    finally:
        run(["docker", "image", "rm", "-f", image])


def validate_document(text, index, request, subject, directory):
    if text.lstrip().startswith("#cloud-config"):
        image = request.getfixturevalue("cloud_validator")
        path = directory / ("config-%d.yaml" % index)
        path.write_text(text)
        try:
            result = container(subject.slug, ["--network", "none", "-v", "%s:/config:ro" % path],
                               image, ["cloud-init", "schema", "--config-file", "/config"])
        finally:
            path.unlink()
    elif re.match(r'^#![^\n]*\b(?:ba|da|k|a)?sh\b', text):
        if not shutil.which("shellcheck"):
            pytest.skip("shellcheck unavailable for rendered bootstrap script")
        result = run(["shellcheck", "--norc", "-"], stdin=text)
    else:
        raise AssertionError("Expected cloud-config or a shell shebang, saw %r" % text[:80])
    checked(result, "validate bootstrap part %d" % index)
