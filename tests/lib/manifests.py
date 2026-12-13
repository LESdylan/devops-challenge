"""Interpret Dockerfile instructions and Kubernetes objects as data."""
import base64
import binascii
import re
import shlex
from string import Template

import yaml


def documents(sources):
    result = []
    for path, content in sources:
        try:
            for doc in yaml.safe_load_all(content):
                if doc is None:
                    continue
                assert isinstance(doc, dict), f"{path}: expected a Kubernetes object, saw {doc!r}"
                result.extend(doc.get("items", []) if doc.get("kind") == "List" else [doc])
        except yaml.YAMLError as exc:
            raise AssertionError(f"Cannot read Kubernetes YAML in {path}: {exc}") from exc
    return result


def workload(objects, kind):
    candidates = [obj for obj in objects if isinstance(obj, dict) and obj.get("kind") == kind]
    named = [obj for obj in candidates if obj.get("metadata", {}).get("name") == "intern-task-app"]
    choices = named or candidates
    assert len(choices) == 1, f"Expected an identifiable app {kind}, found {len(choices)} candidates"
    return choices[0]


def app_container(template):
    containers = template.get("spec", {}).get("containers") or []
    named = [c for c in containers if re.search(r"(?:^|/)intern-task-app(?:[:@]|$)", c.get("image", ""))]
    choices = named or containers
    assert len(choices) == 1, f"Expected one identifiable application container, found {choices!r}"
    return choices[0]


def selector_matches(selector, labels):
    if not selector or not (selector.get("matchLabels") or selector.get("matchExpressions")):
        return False
    if not all(labels.get(k) == v for k, v in selector.get("matchLabels", {}).items()):
        return False
    for expr in selector.get("matchExpressions", []):
        key, op = expr.get("key"), expr.get("operator")
        present, member = key in labels, labels.get(key) in expr.get("values", [])
        if not {"In": present and member, "NotIn": not member, "Exists": present,
                "DoesNotExist": not present}.get(op, False):
            return False
    return True


def service_port(service):
    ports = [p for p in service.get("spec", {}).get("ports", [])
             if p.get("port") == 80 and p.get("protocol", "TCP") == "TCP"]
    assert len(ports) == 1, f"Expected a TCP Service port 80 for HTTP, saw {ports!r}"
    return ports[0]


def referenced_value(entry, objects, namespace):
    source = entry.get("valueFrom", {})
    for field, kind in (("configMapKeyRef", "ConfigMap"), ("secretKeyRef", "Secret")):
        if field not in source:
            continue
        ref = source[field]
        for obj in objects:
            meta = obj.get("metadata", {})
            if (obj.get("kind"), meta.get("name"), meta.get("namespace", "default")) != (
                    kind, ref.get("name"), namespace):
                continue
            key = ref.get("key")
            if kind == "Secret" and key in obj.get("stringData", {}):
                return obj["stringData"][key]
            if key in obj.get("data", {}):
                value = obj["data"][key]
                if kind != "Secret":
                    return value
                try:
                    return base64.b64decode(value, validate=True).decode()
                except (binascii.Error, UnicodeError) as exc:
                    raise AssertionError(f"Invalid encoded port in Secret {ref.get('name')!r}") from exc
        assert ref.get("optional"), f"Deployment PORT references missing {kind} name/key {ref!r}"
        return None
    assert "fieldRef" in source or "resourceFieldRef" in source, f"Invalid Deployment PORT source: {source}"
    raise ValueError(f"Deployment PORT requires the running pod to resolve {source!r}")


def deployment_port(container, objects=(), namespace="default"):
    for entry in container.get("env", []):
        if entry.get("name") == "PORT":
            raw = entry["value"] if "value" in entry else referenced_value(entry, objects, namespace)
            if raw is None:
                return None
            assert str(raw).isdecimal(), f"Expected a numeric Deployment PORT, saw {raw!r}"
            return int(raw)
    return None


def port_agreement(container, service, expected=None):
    ports = [p for p in container.get("ports", []) if p.get("protocol", "TCP") == "TCP"]
    declared = [p.get("containerPort") for p in ports]
    named = {p["name"]: p.get("containerPort") for p in ports if p.get("name")}

    def resolve(value):
        return named.get(value) if isinstance(value, str) else value

    front = service_port(service)
    targets = {"Service": resolve(front.get("targetPort", front["port"]))}
    for key in ("readinessProbe", "livenessProbe"):
        targets[key] = resolve(container.get(key, {}).get("httpGet", {}).get("port"))
    if expected is None:
        expected = targets["Service"]
    assert type(expected) is int and 0 < expected < 65536 and expected in declared, (
        f"Expected declared TCP containerPort {expected!r}, saw {declared}")
    assert all(value == expected for value in targets.values()), (
        f"HTTP traffic must reach port {expected}, resolved targets were {targets}")
    return expected


def build_arg(value, variables, inherited):
    name, equals, default = value.partition("=")
    if equals:
        variables[name] = Template(default.strip('"')).safe_substitute(variables)
    elif name in inherited:
        variables[name] = inherited[name]


def stage_from(value, aliases, args):
    parts = [s for s in shlex.split(value) if not s.startswith("--")]
    assert parts, f"Expected a base reference in FROM {value}"
    ref = Template(parts[0]).safe_substitute(args)
    parent = aliases.get(ref.lower(), {"base": ref, "user": "", "vars": {}})
    stage = dict(parent, vars=dict(parent["vars"]))
    if len(parts) == 3 and parts[1].lower() == "as":
        aliases[parts[2].lower()] = stage
    return stage


def stages(text):
    """Follow named stages and build argument defaults to the final base and USER."""
    instructions = re.sub(r"\\\r?\n\s*", " ", text)
    aliases, args, bases = {}, {}, []
    current = None
    for line in instructions.splitlines():
        fields = line.strip().split(None, 1)
        if len(fields) != 2:
            continue
        op, value = fields[0].upper(), fields[1]
        if op == "ARG":
            build_arg(value, args if current is None else current["vars"], args)
        elif op == "FROM":
            current = stage_from(value, aliases, args)
            bases.append(current["base"])
        elif op == "USER" and current is not None:
            current["user"] = Template(value).safe_substitute(current["vars"])
        elif op == "ENV" and current is not None:
            for assignment in shlex.split(value):
                if "=" in assignment:
                    build_arg(assignment, current["vars"], {})
    assert current, "Expected a FROM instruction identifying the runtime base image"
    return current, list(dict.fromkeys(bases))


def probe_window(container):
    live = container.get("livenessProbe") or {}
    ready = container.get("readinessProbe") or {}
    assert live and ready, f"Expected both probes to detect hangs, saw liveness={live}, readiness={ready}"
    period = live.get("periodSeconds", 10)
    timeout = live.get("timeoutSeconds", 1)
    failures = live.get("failureThreshold", 3)
    readiness = ready.get("periodSeconds", 10)
    assert all(type(v) is int and v > 0 for v in (period, timeout, failures, readiness)), (
        f"Expected positive probe timings, saw {live}, {ready}")
    return period + (failures - 1) * max(period, timeout) + timeout, readiness
