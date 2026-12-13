"""Operations on the test-owned image, containers and BuildKit output."""
import json
import os
import re
import shutil
import socket
import time
import urllib.request
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path

import pytest

from lib.sh import run


OWNER = "itt.owner=tests"
EXPECT = {"/healthz": "ok", "/": "hello from intern-task"}


def session_probe(probe):
    """Report a shared setup failure in each test without repeating expensive work."""
    @lru_cache(None)
    def attempt():
        try:
            return probe(), None
        except AssertionError as exc:
            return None, str(exc)

    def get():
        value, error = attempt()
        assert error is None, error
        return value
    return get


def cli(*args, timeout=600, check=True):
    return run(["docker", *args], timeout=timeout, check=check)


def require_daemon():
    if not shutil.which("docker"):
        pytest.skip("Docker CLI unavailable")
    info = cli("info", "--format", "{{.ServerVersion}}", timeout=15, check=False)
    if not info.ok:
        pytest.skip(f"Docker daemon unavailable: {info.output[-600:]}")


def build(directory, tag, cold=False):
    args = ["docker", "build", "--load", "--progress=plain", "--label", OWNER, "-t", tag]
    return run(args + (["--no-cache"] if cold else []) + ["."], cwd=directory,
               env=dict(os.environ, DOCKER_BUILDKIT="1"))


def require_build(result):
    assert result.ok, f"Expected a successful image build, docker build exited {result.returncode}:\n{result.output[-4000:]}"
    return result


def context_bytes(log):
    ids = re.findall(r"^#(\d+) \[internal\] load build context\s*$", log, re.M)
    sizes = []
    for step in ids:
        matches = re.findall(rf"^#{step} transferring context:\s*([\d.]+)\s*([kMGT]?B)\b", log, re.M | re.I)
        assert matches, f"BuildKit did not report bytes for context step #{step}:\n{log[-2500:]}"
        sizes.append(max(float(n) * 1000 ** ["B", "KB", "MB", "GB", "TB"].index(u.upper())
                         for n, u in matches))
    assert ids or re.search(r"^#\d+ exporting to image", log, re.M), f"Missing BuildKit context evidence:\n{log[-2500:]}"
    return round(sum(sizes))


def executed_steps(log):
    headers = dict(re.findall(r"^#(\d+) \[(?:[^\]]*?\s)?\d+/\d+\] (.+)$", log, re.M))
    steps = {k: v for k, v in headers.items() if not v.startswith("FROM ")}
    finished = dict(re.findall(r"^#(\d+) (DONE|CACHED)\b", log, re.M))
    assert headers and steps.keys() <= finished.keys(), f"Incomplete BuildKit step evidence:\n{log[-4000:]}"
    return [v for k, v in steps.items() if finished[k] != "CACHED"]


def image_size(tag):
    return int(cli("image", "inspect", "--format", "{{.Size}}", tag).stdout.strip())


def prepare_bases(bases):
    for base in bases:
        if base != "scratch" and not cli("image", "inspect", base, check=False).ok:
            cli("pull", base)


@contextmanager
def temporary_tag(tag):
    old = cli("image", "inspect", "--format", "{{.Id}}", tag, check=False)
    try:
        yield tag
    finally:
        current = cli("image", "inspect", "--format", "{{.Id}}", tag, check=False)
        if current.ok and current.stdout != old.stdout:
            cli("image", "rm", tag)
        if old.ok and current.stdout != old.stdout:
            cli("tag", old.stdout.strip(), tag)


@contextmanager
def running(image, name, *options):
    created = cli("create", "--label", OWNER, "--name", name, *options, image)
    container_id = created.stdout.strip()
    try:
        cli("start", container_id)
        yield name
    finally:
        cli("rm", "-f", container_id)


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def first_response_seconds(image, name, port):
    """From `docker run` to the first HTTP 200, asked from the host every 10 ms."""
    host = free_port()
    url = "http://127.0.0.1:%d/healthz" % host
    start = time.monotonic()
    with running(image, name, "-p", "127.0.0.1:%d:%d" % (host, port)):
        while time.monotonic() < start + 15:
            try:
                with urllib.request.urlopen(url, timeout=0.5):
                    return time.monotonic() - start
            except OSError:
                time.sleep(0.01)
        raise AssertionError("No HTTP 200 on port %d within 15 s of start\n%s" % (port, diagnose(name)))


def diagnose(name):
    state = cli("inspect", "-f", "{{json .State}}", name, check=False)
    logs = cli("logs", "--tail", "20", name, check=False)
    return f"{name}: {state.output.strip()}\n{logs.output[-1600:]}"


HTTP = """import http.client, json, socket, sys
c = http.client.HTTPConnection(socket.gethostbyname(socket.gethostname()), int(sys.argv[1]), timeout=1)
c.request('GET', sys.argv[2])
r = c.getresponse()
print(json.dumps([r.status, r.read(1024).decode()]))
"""


def request(name, port, path):
    result = cli("exec", name, "python", "-c", HTTP, str(port), path, timeout=4, check=False)
    if not result.ok:
        return None, result.output[-500:]
    try:
        status, body = json.loads(result.stdout)
        return status, body.rstrip("\r\n")
    except (ValueError, TypeError) as exc:
        raise AssertionError(f"Invalid HTTP observation from {name}: {result.output}") from exc


def wait_http(name, fixed_port=None):
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        logs = cli("logs", "--tail", "30", name, check=False)
        found = re.search(r"listening on 0\.0\.0\.0:(\d+)", logs.output)
        ports = [fixed_port] if fixed_port else ([int(found[1])] if found else [5000, 8080])
        for port in ports:
            status, last = request(name, port, "/healthz")
            if status == 200:
                return port
        time.sleep(0.15)
    raise AssertionError(f"Expected HTTP 200 on {ports}, last response {status}: {last}\n{diagnose(name)}")


def copy_context(source, target):
    assert source.is_dir(), f"Missing app build context: {source}"
    # Keep links as links. Docker confines them to the context during COPY.
    directory = Path(shutil.copytree(source, target, symlinks=True))
    for control in ("Dockerfile", ".dockerignore", "Dockerfile.dockerignore"):
        assert (directory / control).resolve().is_relative_to(directory), (
            f"Build control file points outside the temporary context: {control}")
    return directory
