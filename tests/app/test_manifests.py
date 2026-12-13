import re
import shutil

import pytest

from lib import docker, manifests as m
from lib.sh import run

required = pytest.mark.required
excellence = pytest.mark.excellence
static = pytest.mark.static


@required
@static
def test_a01_deliverables_exist(subject):
    paths = [subject.dockerfile, subject.k8s_dir / "deployment.yaml", subject.k8s_dir / "service.yaml"]
    missing = [str(p) for p in paths if not p.is_file()]
    assert not missing, f"Cannot build and deploy the app. Missing required files: {missing}"


@required
@static
def test_a02_deployment_selects_template(resources):
    obj = resources("Deployment")
    labels = obj.get("spec", {}).get("template", {}).get("metadata", {}).get("labels", {})
    name = obj.get("metadata", {}).get("name")
    selector = obj.get("spec", {}).get("selector", {})
    assert name == "intern-task-app", f"Expected Deployment intern-task-app, saw {name!r}"
    assert labels.get("app") == name and m.selector_matches(selector, labels), (
        f"Deployment must select pods labeled app={name}, saw selector {selector} and labels {labels}")


@required
@static
def test_a03_health_probes(container_spec):
    for key in ("readinessProbe", "livenessProbe"):
        probe = container_spec().get(key, {})
        assert probe.get("httpGet", {}).get("path") == "/healthz", f"Expected {key} GET /healthz, saw {probe}"


@required
@static
def test_a04_service_routes_to_app(resources):
    svc = resources("Service")
    name = svc.get("metadata", {}).get("name")
    selector = svc.get("spec", {}).get("selector", {})
    labels = resources("Deployment").get("spec", {}).get("template", {}).get("metadata", {}).get("labels", {})
    assert name == "intern-task-app", f"Expected Service intern-task-app, saw {name!r}"
    assert selector.get("app") == name and all(labels.get(k) == v for k, v in selector.items()), (
        f"Service must route to the app pods, saw selector {selector} and labels {labels}")
    m.service_port(svc)


@required
@static
def test_a05_local_image_policy(container_spec):
    app = container_spec()
    policy, image = app.get("imagePullPolicy"), app.get("image", "")
    tag = image.split("@")[0].split("/")[-1].partition(":")[2]
    assert policy in ("Never", "IfNotPresent") and tag not in ("", "latest"), (
        f"Expected a versioned local image with Never or IfNotPresent, saw {image!r} and {policy!r}")


@required
@pytest.mark.parametrize("runtime", [pytest.param(False, marks=static, id="manifest"),
                                     pytest.param(True, marks=pytest.mark.docker, id="image-port")])
def test_a06_ports_agree(resources, container_spec, runtime, request, built, image_tag, subject):
    app = container_spec()
    override = request.getfixturevalue("port_override")
    port = request.getfixturevalue("k8s_port") if runtime else override
    expected = m.port_agreement(app, resources("Service"), port)
    if runtime and override is not None:
        built()
        name = f"itt-{subject.slug}-deployment-port"
        with docker.running(image_tag, name, "-e", f"PORT={expected}") as instance:
            docker.wait_http(instance, fixed_port=expected)


@excellence
@static
def test_a07_missing_image_fails_locally(container_spec):
    policy = container_spec().get("imagePullPolicy")
    assert policy == "Never", f"Expected Never to avoid a registry lookup on a cache miss, saw {policy!r}"


@excellence
@static
def test_a08_final_user_is_numeric_nonroot(dockerfile):
    user = m.stages(dockerfile())[0]["user"]
    uid = user.partition(":")[0]
    assert uid.isdecimal() and int(uid) > 0, f"Expected numeric non-root USER for runAsNonRoot, saw {user!r}"


@excellence
@static
def test_a09_security_context(resources, container_spec):
    pod = resources("Deployment").get("spec", {}).get("template", {}).get("spec", {})
    ctx = container_spec().get("securityContext", {})
    effective = dict(pod.get("securityContext", {}), **ctx)
    assert effective.get("runAsNonRoot") is True, f"Expected enforced non-root execution, saw {effective}"
    assert ctx.get("allowPrivilegeEscalation") is False, f"Expected privilege escalation disabled, saw {ctx}"
    assert ctx.get("readOnlyRootFilesystem") is True, f"Expected a read-only root filesystem, saw {ctx}"
    assert "ALL" in ctx.get("capabilities", {}).get("drop", []), f"Expected all capabilities dropped, saw {ctx}"
    assert effective.get("seccompProfile", {}).get("type") == "RuntimeDefault", (
        f"Expected RuntimeDefault syscall filtering, saw {effective}")


@excellence
@static
def test_a10_cpu_memory_bounded(container_spec):
    resources = container_spec().get("resources", {})
    for kind in ("requests", "limits"):
        for resource in ("cpu", "memory"):
            value = resources.get(kind, {}).get(resource)
            assert value is not None and str(value).strip(), f"Missing {kind}.{resource} in {resources}"


@excellence
@static
def test_a11_base_pinned_by_digest(dockerfile):
    _, bases = m.stages(dockerfile())
    mutable = [ref for ref in bases if ref != "scratch" and not re.search(r"@sha256:[0-9a-f]{64}$", ref)]
    assert not mutable, f"Expected immutable FROM references, saw {mutable}"


@pytest.mark.reviewer
@static
def test_a12_hang_detection_budget(container_spec):
    detection, readiness = m.probe_window(container_spec())
    assert detection < 60 and readiness <= detection, (
        f"Expected liveness detection under 60 s and readiness at least as frequent, "
        f"saw detection {detection}s and readiness period {readiness}s")


@excellence
@pytest.mark.parametrize("measure", [pytest.param(False, marks=static, id="dockerignore"),
                                     pytest.param(True, marks=pytest.mark.docker, id="transfer")])
def test_a13_small_build_context(subject, measure, built):
    path = subject.app_dir / ".dockerignore"
    assert path.is_file(), f"Expected {path} to limit the context sent to Docker"
    if measure:
        count = docker.context_bytes(built().output)
        assert count < 64000, f"Expected under 64 kB transferred to Docker, saw {count} bytes"


@pytest.mark.required
@pytest.mark.static
def test_a14_schema_valid_as_the_challenge_ci_checks(subject):
    if not shutil.which("kubeconform"):
        pytest.skip("kubeconform is not installed (make tools)")
    assert subject.k8s_dir.is_dir(), f"Expected manifests in {subject.k8s_dir}"
    result = run(["kubeconform", "-summary", "-strict", str(subject.k8s_dir)])
    assert result.ok, "kubeconform -strict rejects the manifests, as the challenge's own CI would:\n" + result.output[-1500:]
