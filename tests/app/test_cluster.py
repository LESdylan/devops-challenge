import time

import pytest

from lib import docker, kube

pytestmark = pytest.mark.k8s


@pytest.mark.required
def test_a40_unmodified_rollout(cluster):
    _, result, pods, events, _ = cluster()
    assert result.ok and any(kube.is_ready(p) for p in pods), (
        f"Expected Ready pods within 60 s of apply, saw {result.output}\n"
        f"{kube.pod_states(pods)}\n{[e.get('message') for e in events][-8:]}")


@pytest.mark.required
def test_a41_rollout_without_pulls_or_restarts(cluster):
    _, result, pods, events, history = cluster()
    errors = kube.pull_errors(history + pods, events)
    assert not errors, f"Expected local image availability throughout rollout, saw {errors}"
    states = kube.pod_states(pods)
    assert result.ok and states and all(states.values()), f"Expected app container statuses after rollout: {result.output} {states}"
    counts = {name: [s.get("restartCount") for s in statuses] for name, statuses in states.items()}
    assert all(n == 0 for pod in counts.values() for n in pod), f"Expected zero restarts after rollout, saw {counts}"


@pytest.mark.required
def test_a42_http_through_service(cluster):
    live = cluster()[0]
    with kube.forwarded(live) as port:
        for path, body in docker.EXPECT.items():
            seen = kube.service_response(port, path)
            assert seen == (200, body), f"Expected Service GET {path} to return 200 {body!r}, saw {seen}"


@pytest.mark.reviewer
def test_a43_hang_removed_and_restarted(cluster, container_spec, metrics):
    live = cluster()[0]
    pod = live.ready_pod()
    uid, node = pod["metadata"]["uid"], pod["spec"]["nodeName"]
    assert uid in live.endpoint_uids(), f"Expected Ready pod {uid} in the Service before freezing"
    app = container_spec()["name"]
    started = time.monotonic()
    try:
        docker.cli("exec", node, "pkill", "-STOP", "-f", "app.py", timeout=5)
        elapsed = kube.wait_for_restart(live, pod, app, started)
        metrics.record("k8s_hang_detect_seconds", elapsed, "s")
        kube.wait_recovered(live, pod)
    finally:
        docker.cli("exec", node, "pkill", "-CONT", "-f", "app.py", check=False)


@pytest.mark.excellence
def test_a44_ready_pod_terminates_promptly(cluster, metrics):
    live = cluster()[0]
    pod = live.ready_pod()["metadata"]["name"]
    result = live.ctl("delete", "pod", pod, "--wait=true", "--timeout=65s", timeout=70, check=False)
    metrics.record("k8s_pod_delete_seconds", result.seconds, "s")
    assert result.ok and result.seconds < 10, (
        f"Expected {pod} deletion under 10 s, saw {result.seconds:.2f} s and exit {result.returncode}: {result.output}")
