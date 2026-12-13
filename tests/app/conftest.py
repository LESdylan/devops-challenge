import os
import shutil
import time
from contextlib import ExitStack
from functools import lru_cache

import pytest

from lib import docker, kube, manifests
from lib.subject import CACHE_DIR


@pytest.fixture(scope="session")
def dockerfile(subject):
    @lru_cache(None)
    def read():
        path = subject.dockerfile
        assert path.is_file(), f"Expected {path} to build the application image, file is missing"
        assert path.resolve().is_relative_to(subject.root), f"Dockerfile points outside checkout: {path}"
        return path.read_text()
    return read


@pytest.fixture(scope="session")
def manifest_objects(subject):
    @lru_cache(None)
    def objects():
        directory = subject.k8s_dir
        paths = sorted(p for p in directory.glob("*") if p.suffix in (".yaml", ".yml"))
        assert paths, f"Expected Kubernetes YAML in {directory}, found none to deploy"
        assert all(p.resolve().is_relative_to(subject.root) for p in paths), f"External YAML link in {directory}"
        return manifests.documents((p, p.read_text()) for p in paths)

    return objects


@pytest.fixture(scope="session")
def resources(manifest_objects):
    return lambda kind: manifests.workload(manifest_objects(), kind)


@pytest.fixture(scope="session")
def container_spec(resources):
    def container():
        template = resources("Deployment").get("spec", {}).get("template", {})
        return manifests.app_container(template)
    return container


@pytest.fixture(scope="session")
def image_tag(subject):
    return f"intern-task-app:{subject.slug}"


@pytest.fixture(scope="session")
def built(subject, dockerfile, image_tag, tmp_path_factory, metrics):
    with ExitStack() as stack:
        @docker.session_probe
        def cold():
            _, bases = manifests.stages(dockerfile())
            docker.require_daemon()
            docker.prepare_bases(bases)
            tmp = tmp_path_factory.mktemp(f"build-{subject.slug}")
            context = docker.copy_context(subject.app_dir, tmp / "context")
            stack.enter_context(docker.temporary_tag(image_tag))
            result = docker.build(context, image_tag, cold=True)
            metrics.record("build_cold_seconds", result.seconds, "s")
            if result.ok:
                metrics.record("image_size_bytes", docker.image_size(image_tag), "bytes")
            return result
        yield lambda: docker.require_build(cold())


@pytest.fixture(scope="session")
def default_app(built, image_tag, subject, metrics):
    with ExitStack() as stack:
        @docker.session_probe
        def start():
            built()
            before = time.monotonic()
            name = stack.enter_context(docker.running(image_tag, f"itt-{subject.slug}-default"))
            port = docker.wait_http(name)
            metrics.record("startup_seconds", time.monotonic() - before, "s")
            return name, port
        yield start


@pytest.fixture(scope="session")
def image_port(default_app):
    return default_app()[1]


@pytest.fixture(scope="session")
def port_override(container_spec, manifest_objects, resources):
    namespace = resources("Deployment").get("metadata", {}).get("namespace", "default")
    try:
        return manifests.deployment_port(container_spec(), manifest_objects(), namespace)
    except ValueError as exc:
        pytest.skip(str(exc))


@pytest.fixture(scope="session")
def k8s_port(port_override, request):
    return port_override if port_override is not None else request.getfixturevalue("image_port")


@pytest.fixture(scope="session")
def cluster(subject, resources, built, image_tag, tmp_path_factory, metrics):
    with ExitStack() as stack:
        @docker.session_probe
        def start():
            resources("Deployment")
            resources("Service")
            built()
            kind = CACHE_DIR / "bin" / "kind"
            if not os.access(kind, os.X_OK) or not shutil.which("kubectl"):
                pytest.skip(f"Cluster needs executable {kind} and kubectl")
            tmp = tmp_path_factory.mktemp(f"kind-{subject.slug}")
            return stack.enter_context(kube.deployed(subject, kind, tmp, image_tag, metrics))
        yield start
