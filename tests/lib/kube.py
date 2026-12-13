"""Manage a disposable kind cluster and observe the deployed application."""
import fcntl
import http.client
import json
import os
import re
import subprocess
import tempfile
import time
from contextlib import contextmanager

from lib import docker
from lib.sh import run


APP = "intern-task-app"
DEPLOY = f"deployment/{APP}"
# Stock node image shipped by the Makefile's kind v0.33.0.
NODE_BASE = "kindest/node:v1.37.0@sha256:a1ed56cfb0e7b93589bdf97c8cd566405a265939e3620fc4f5de89adff580ae5"


@contextmanager
def labeled_node_image(tmp, slug):
    # Docker containers inherit their image labels, including nodes started by kind.
    directory = tmp / "node-image"
    directory.mkdir()
    (directory / "Dockerfile").write_text(f"FROM {NODE_BASE}\n")
    with docker.temporary_tag(f"itt-kind-node:{slug}") as tag:
        docker.require_build(docker.build(directory, tag))
        yield tag


def load_local(kind, cluster, image):
    # All subjects share this alias. Lock a stable directory fd across pytest processes.
    fd = os.open(tempfile.gettempdir(), os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        with docker.temporary_tag(f"{APP}:local") as alias:
            docker.cli("tag", image, alias)
            run([kind, "load", "docker-image", alias, "--name", cluster], check=True)
    finally:
        os.close(fd)


class Cluster:
    def __init__(self, tmp):
        self.tmp = tmp
        self.command = ["kubectl", "--kubeconfig", tmp / "config", "--cache-dir", tmp / "cache"]

    def ctl(self, *args, timeout=20, check=True):
        return run([*self.command, *args], timeout=timeout, check=check)

    def get(self, resource, *args):
        return json.loads(self.ctl("get", resource, *args, "-o", "json").stdout)

    def pods(self):
        return self.get("pods", "-l", f"app={APP}")["items"]

    def events(self):
        return self.get("events")["items"]

    def pod_history(self, version):
        # Replay from just before apply so even a short-lived waiting state is visible.
        query = f"/api/v1/namespaces/default/pods?watch=true&resourceVersion={version}&timeoutSeconds=2"
        log = self.ctl("get", "--raw", query).stdout
        events = [json.loads(line) for line in log.splitlines() if line.strip()]
        assert all(e.get("type") != "ERROR" for e in events), f"Could not read rollout pod history: {events[-1:]}"
        return [e["object"] for e in events if e["type"] in ("ADDED", "MODIFIED", "DELETED")]

    def endpoint_uids(self):
        slices = self.get("endpointslices", "-l", f"kubernetes.io/service-name={APP}")
        return {e.get("targetRef", {}).get("uid") for group in slices["items"]
                for e in group.get("endpoints", []) if e.get("conditions", {}).get("ready") is not False}

    def rollout(self):
        return self.ctl("rollout", "status", DEPLOY, "--timeout=60s", timeout=70, check=False)

    def ready_pod(self):
        result = self.rollout()
        pods = self.pods()
        ready = [p for p in pods if is_ready(p) and not p["metadata"].get("deletionTimestamp")]
        assert result.ok and ready, f"Expected a Ready app pod, saw {pod_states(pods)}\n{result.output}"
        return ready[0]


def is_ready(pod):
    return any(c["type"] == "Ready" and c["status"] == "True"
               for c in pod["status"].get("conditions", []))


def pod_states(pods):
    return {p["metadata"]["name"]: container_statuses(p) for p in pods}


def container_statuses(pod):
    return pod["status"].get("containerStatuses", []) + pod["status"].get("initContainerStatuses", [])


def restart_count(pod, container):
    statuses = pod["status"].get("containerStatuses", [])
    matches = [s["restartCount"] for s in statuses if s["name"] == container]
    assert len(matches) == 1, f"Missing restart count for app container {container!r}: {statuses}"
    return matches[0]


def pull_errors(pods, events):
    reasons = ("ImagePullBackOff", "ErrImagePull")
    errors = [s["state"] for pod in pods for s in container_statuses(pod)
              if s.get("state", {}).get("waiting", {}).get("reason") in reasons]
    for event in events:
        if event.get("involvedObject", {}).get("kind") != "Pod":
            continue
        msg = event.get("message", "")
        if any(reason in msg for reason in reasons) or "back-off pulling image" in msg.lower():
            errors.append(msg)
    return errors


@contextmanager
def deployed(subject, kind, tmp, image, metrics):
    name = f"itt-{subject.slug}"
    existing = run([kind, "get", "clusters"], check=True)
    assert name not in existing.stdout.splitlines(), f"Cluster {name} already exists. Expected an unused test name."
    cluster = Cluster(tmp)
    config = ["--name", name, "--kubeconfig", tmp / "config"]
    with labeled_node_image(tmp, subject.slug) as node_image:
        with kind_cluster(kind, config, node_image):
            load_local(kind, name, image)
            directory = docker.copy_context(subject.k8s_dir, tmp / "k8s")
            assert all(p.resolve().is_relative_to(directory) for p in directory.iterdir()), (
                f"Cannot apply external manifest links from {directory}")
            version = cluster.get("pods")["metadata"]["resourceVersion"]
            cluster.ctl("apply", "-f", directory, timeout=60)
            rollout = cluster.rollout()
            metrics.record("k8s_rollout_seconds", rollout.seconds, "s")
            pods, events = cluster.pods(), cluster.events()
            yield cluster, rollout, pods, events, cluster.pod_history(version)


@contextmanager
def kind_cluster(kind, config, node_image):
    try:
        run([kind, "create", "cluster", *config, "--image", node_image, "--wait", "120s"], check=True)
        yield
    finally:
        run([kind, "delete", "cluster", *config], check=True)


@contextmanager
def forwarded(cluster):
    log = cluster.tmp / "port-forward.log"
    args = [*cluster.command, "port-forward", "--address", "127.0.0.1", f"service/{APP}", ":80"]
    with log.open("wb") as stream:
        process = subprocess.Popen(args, stdout=stream, stderr=subprocess.STDOUT)
        try:
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline and process.poll() is None:
                match = re.search(r"Forwarding from 127\.0\.0\.1:(\d+)", log.read_text())
                if match:
                    yield int(match[1])
                    return
                time.sleep(0.1)
            raise AssertionError(f"Expected a loopback forward to Service port 80: {log.read_text()}")
        finally:
            if process.poll() is None:
                process.terminate()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def service_response(port, path):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=4)
    try:
        conn.request("GET", path)
        response = conn.getresponse()
        return response.status, response.read(1024).decode().rstrip("\r\n")
    except (OSError, http.client.HTTPException) as exc:
        raise AssertionError(f"Service forward on port {port} failed for GET {path}: {exc}") from exc
    finally:
        conn.close()


def wait_for_restart(cluster, pod, container, started):
    uid, name = pod["metadata"]["uid"], pod["metadata"]["name"]
    baseline = restart_count(pod, container)
    removed, count, endpoints = False, baseline, {uid}
    while time.monotonic() < started + 90:
        endpoints = cluster.endpoint_uids()
        current = cluster.get(f"pod/{name}")
        count = restart_count(current, container)
        removed = removed or uid not in endpoints
        if removed and count > baseline and time.monotonic() < started + 90:
            return time.monotonic() - started
        time.sleep(0.4)
    raise AssertionError(f"Within 90 s expected {name} out of endpoints and restarted. "
                         f"Removed={removed}, restartCount={baseline}->{count}, ready endpoints={endpoints}")


def wait_recovered(cluster, pod):
    name, uid = pod["metadata"]["name"], pod["metadata"]["uid"]
    result = cluster.ctl("wait", "--for=condition=Ready", f"pod/{name}", "--timeout=60s", timeout=65)
    assert result.ok and is_ready(cluster.get(f"pod/{name}")), f"Expected recovered Ready pod {uid}: {result.output}"
