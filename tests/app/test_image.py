import statistics
import time

import pytest

from lib import docker

pytestmark = pytest.mark.docker


@pytest.mark.required
def test_a20_image_builds(built):
    built()


@pytest.mark.required
def test_a21_default_responses(default_app):
    name, port = default_app()
    for path, body in docker.EXPECT.items():
        seen = docker.request(name, port, path)
        assert seen == (200, body), f"Expected GET {path} on port {port} to return 200 {body!r}, saw {seen}"


@pytest.mark.required
def test_a22_port_override(built, image_tag, subject):
    built()
    with docker.running(image_tag, f"itt-{subject.slug}-override", "-e", "PORT=18123") as name:
        docker.wait_http(name, fixed_port=18123)


@pytest.mark.excellence
def test_a23_nonroot_uid(default_app):
    name, _ = default_app()
    uid = docker.cli("exec", name, "id", "-u").stdout.strip()
    assert uid.isdecimal() and int(uid) > 0, f"Expected a non-root runtime UID, id -u returned {uid!r}"


@pytest.mark.excellence
def test_a24_serves_with_restricted_permissions(built, image_tag, subject):
    built()
    options = ["--read-only", "--cap-drop", "ALL", "--security-opt", "no-new-privileges"]
    with docker.running(image_tag, f"itt-{subject.slug}-restricted", *options) as name:
        port = docker.wait_http(name)
        seen = docker.request(name, port, "/")
        assert seen == (200, docker.EXPECT["/"]), f"Expected app response under restricted permissions, saw {seen}"


@pytest.mark.excellence
def test_a25_orphans_are_reaped(built, image_tag, subject, metrics):
    built()
    spawn = "import subprocess; subprocess.Popen(['python','-c','pass'], close_fds=True)"
    census = """import glob
zombies = []
for path in glob.glob('/proc/[0-9]*/stat'):
    try:
        if open(path).read().rsplit(')', 1)[1].split()[0] == 'Z':
            zombies.append(path.split('/')[2])
    except FileNotFoundError:
        pass
print(' '.join(zombies))
"""
    with docker.running(image_tag, f"itt-{subject.slug}-orphans") as name:
        docker.wait_http(name)
        for _ in range(5):
            docker.cli("exec", name, "python", "-c", spawn)
        time.sleep(2)
        zombies = docker.cli("exec", name, "python", "-c", census).stdout.split()
        metrics.record("zombies_leaked", len(zombies), "processes")
        assert not zombies, f"Expected PID 1 to reap orphan children, saw zombie PIDs {zombies}"


@pytest.mark.excellence
def test_a26_graceful_stop(built, image_tag, subject, metrics):
    built()
    with docker.running(image_tag, f"itt-{subject.slug}-stop") as name:
        docker.wait_http(name)
        result = docker.cli("stop", "-t", "10", name)
        code = docker.cli("inspect", "-f", "{{.State.ExitCode}}", name).stdout.strip()
        metrics.record("stop_seconds", result.seconds, "s")
        assert result.seconds < 3 and code != "137", (
            f"Expected graceful stop under 3 s without SIGKILL, saw {result.seconds:.2f} s and exit {code}")


@pytest.mark.excellence
def test_a29_first_response_is_prompt(image_tag, image_port, subject, metrics):
    times = [docker.first_response_seconds(image_tag, f"itt-{subject.slug}-start{i}", image_port) for i in range(5)]
    median = statistics.median(times)
    metrics.record("startup_seconds", median, "s")
    assert median < 2, f"Expected a first response within 2 s of docker run, saw a median of {median:.2f} s over {times}"


# Only modules loaded from source count: frozen ones (io, os, ...) need no bytecode.
UNCOMPILED = """import importlib.machinery, importlib.util, os, sys
before = set(sys.modules)
import http.server
missing = []
for name in sorted(set(sys.modules) - before):
    spec = sys.modules[name].__spec__
    if spec and isinstance(spec.loader, importlib.machinery.SourceFileLoader):
        if not os.path.exists(importlib.util.cache_from_source(spec.origin)):
            missing.append(name)
print(" ".join(missing))
"""


@pytest.mark.excellence
def test_a30_imports_are_precompiled(built, image_tag):
    built()
    # Read-only and -B: nothing this check runs can write the bytecode it looks for.
    seen = docker.cli("run", "--rm", "--label", docker.OWNER, "--read-only", "--entrypoint", "python",
                      image_tag, "-B", "-c", UNCOMPILED)
    missing = seen.stdout.split()
    assert not missing, (
        f"Expected bytecode in the image for every module the app imports, {len(missing)} are compiled "
        f"again at each start: {' '.join(missing[:8])}"
    )
