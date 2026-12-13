"""Decode bootstrap data without executing shell, cloud-init, or embedded files."""
import base64
import binascii
import gzip
import re
import shlex
from dataclasses import dataclass
from email import policy
from email.parser import BytesParser

import yaml


def unpack(data, encoding):
    try:
        if encoding in ("b64", "base64", "gz+b64", "gzip+base64", "gz+base64", "gzip+b64"):
            data = base64.b64decode(b"".join(data.split()), validate=True)
        if encoding.startswith(("gz", "gzip")) or data.startswith(b"\x1f\x8b"):
            data = gzip.decompress(data)
        return data
    except (ValueError, EOFError, OSError) as exc:
        raise AssertionError("Invalid %s bootstrap payload: %s" % (encoding, exc)) from exc


def parts(raw):
    msg = BytesParser(policy=policy.default).parsebytes(raw)
    if msg.is_multipart():
        for part in msg.walk():
            if not part.is_multipart():
                yield unpack(part.get_payload(decode=True) or b"", "")
    else:
        yield raw


def cloud_config(text):
    try:
        cfg = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise AssertionError("Invalid cloud-config YAML: %s" % exc) from exc
    assert isinstance(cfg, dict), "Expected a cloud-config mapping, saw %r" % type(cfg).__name__
    return cfg


@dataclass
class Bootstrap:
    size: int
    documents: list
    configs: list
    files: dict
    commands: list

    @property
    def text(self):
        chunks = self.documents + [v.decode(errors="replace") for v in self.files.values()] + self.commands
        return "\n".join(chunks)

    @property
    def executable(self):
        chunks = [s for s in self.documents if not s.lstrip().startswith("#cloud-config")]
        chunks += self.commands + [v.decode(errors="replace") for k, v in self.files.items()
                                   if not k.endswith(("/Dockerfile", "/app.py"))]
        return "\n".join(line for s in chunks for line in s.replace("\\\n", " ").splitlines()
                         if not line.lstrip().startswith("#"))


def decode(value, encoded=False):
    data = value.encode()
    if encoded or not data.lstrip().startswith((b"#", b"Content-", b"MIME-")):
        try:
            data = base64.b64decode(b"".join(data.split()), validate=True)
        except binascii.Error:
            assert not encoded, "Invalid base64 in user_data_base64"
    view = Bootstrap(len(data), [], [], {}, [])
    for raw in parts(unpack(data, "")):
        text = raw.decode(errors="replace")
        view.documents.append(text)
        if text.lstrip().startswith("#cloud-config"):
            cfg = cloud_config(text)
            view.configs.append(cfg)
            for item in cfg.get("write_files") or []:
                content = item.get("content", "")
                content = content if isinstance(content, bytes) else str(content).encode()
                view.files[item["path"]] = unpack(content, item.get("encoding", ""))
            for line in cfg.get("runcmd") or []:
                view.commands.append(shlex.join(map(str, line)) if isinstance(line, list) else str(line))
    return view


PORT_ENV = re.compile(r"""(?im)^[ \t]*ENV[ \t]+(?:[^\n]*?[ \t])?PORT(?:=|[ \t]+)["']?(\d+)\b""")


def port_declaration(text):
    stages = list(re.finditer(r"(?im)^[ \t]*FROM[ \t]+", text))
    matches = list(PORT_ENV.finditer(text, stages[-1].start() if stages else 0))
    return matches[-1] if matches else None


def image_port(text):
    match = port_declaration(text)
    return int(match[1]) if match else 5000


def with_image_port(text, port):
    match = port_declaration(text)
    if match:
        return text[:match.start(1)] + str(port) + text[match.end(1):]
    return text + "\nENV PORT=%d\n" % port


def docker_runs(view):
    return re.findall(r'\bdocker\s+(?:container\s+)?run\b[^\n]*', view.executable)


def port_overrides(view):
    return [v for cmd in docker_runs(view) for v in
            re.findall(r'(?:^|\s)(?:-e\s*|--env[=\s]+)["\']?PORT=([^\s"\']+)', cmd)]


def host_port(view, default):
    vals = port_overrides(view)
    return int(vals[-1]) if vals and vals[-1].isdigit() else default


def listens_on(view, image, port):
    for cmd in docker_runs(view):
        env = re.findall(r"""(?:^|\s)(?:-e\s*|--env[=\s]+)["']?PORT(?:=([^\s"']+))?""", cmd)
        if env and env[-1] != str(port):
            return False
        if not env and (image != port or "--env-file" in cmd):
            return False
        published = re.findall(r'(?:^|\s)(?:-p\s*|--publish(?:=|\s+))(\S+)', cmd)
        if published and not any(p.split(":")[-1].split("/")[0] == str(port) for p in published):
            return False
    return bool(docker_runs(view))


def nonroot_sudo(view):
    for cfg in view.configs:
        for u in cfg.get("users") or []:
            if isinstance(u, dict) and u.get("name") not in (None, "root") and "NOPASSWD" in str(u.get("sudo")):
                return True
    for args in re.findall(r"\b(?:useradd|adduser)\s+([^\n;&]+)", view.executable):
        for name in re.findall(r"[\w-]+", args):
            if name != "root" and re.search(r"\b" + re.escape(name) + r"\s+ALL\s*=.*NOPASSWD", view.executable):
                return True
    return False


def installs_docker(view):
    packages = [str(p[0] if isinstance(p, list) else p) for cfg in view.configs for p in cfg.get("packages", [])]
    return (any(p in ("docker", "docker.io", "docker-ce", "moby-engine") for p in packages)
            or re.search(r'\b(?:apt(?:-get)?|yum|dnf|apk)\s+[^\n]*(?:install|add)\s+[^\n]*?\b'
                         r'(?:docker(?:\.io|-ce)?|moby-engine)(?=[\s=;&]|$)', view.executable, re.M))


def carries(view, suffix, data):
    if any(v == data and (p == suffix or p.endswith("/" + suffix)) for p, v in view.files.items()):
        return True
    token = base64.b64encode(data).decode()
    for line in view.executable.splitlines():
        if token in line and "base64" in line and suffix in line and ">" in line:
            return True
    for m in re.finditer(r"""(?m)^([^\n]*?<<-?['"]?(\w+)['"]?[^\n]*)\n([\s\S]*?)^\2$""", view.text):
        if suffix in m[1] and m[3].encode() == data:
            return True
    return False


def commands(view):
    """What the bootstrap runs, without what it merely prints: an echo that mentions a command is not that command."""
    return "\n".join(line for line in view.executable.splitlines()
                     if not re.match(r"\s*(echo|printf|logger)\b", line))


def builds(view, dockerfile, app):
    script = commands(view)
    fetch = re.search(r'\bgit\s+clone\s+\S+', script) and "intern-task-app" in script
    return bool(re.search(r'\bdocker\s+(?:buildx\s+)?build\s+', script)
                and (fetch or (carries(view, "Dockerfile", dockerfile) and carries(view, "app/app.py", app))))


def runs_built_image(view):
    """The unit must run the image that was built, not something else that happens to serve HTTP."""
    builds = re.findall(r'\bdocker\s+(?:buildx\s+)?build\b[^\n]*', commands(view))
    tags = [t for cmd in builds for t in re.findall(r'(?:-t\s*|--tag[=\s]+)["\']?([^\s"\']+)', cmd)]
    return not tags or any(tag in cmd.split() for cmd in docker_runs(view) for tag in tags)


def self_check(view, port):
    """After starting the service, does the bootstrap ask the app, so a dead container fails cloud-init?"""
    return bool(re.search(r"\b(curl|wget)\b[^\n]*(127\.0\.0\.1|localhost):%d\b" % port, view.executable))


def ssh_rules(view):
    return [line.strip() for line in view.executable.splitlines()
            if re.match(r"\s*ufw\s+(?:allow|limit)\b.*\b(?:22|ssh|OpenSSH)\b", line)]


def service(view):
    units = {k.rsplit("/", 1)[-1]: v.decode(errors="replace") for k, v in view.files.items()
             if k.endswith(".service")}
    for m in re.finditer(r'>\s*[^\n ]*/([\w@.-]+\.service)\s*<<-?\s*[\'"]?(\w+)[\'"]?\s*\n(.*?)^\2$',
                         view.executable, re.M | re.S):
        units[m[1]] = m[3]
    for name, body in units.items():
        enabled = re.search(r'\bsystemctl\s+enable\s+(?:--\S+\s+)*' + re.escape(name[:-8]) +
                            r'(?:\.service)?(?=\s|$)', view.executable)
        if (enabled and re.search(r'(?m)^\s*WantedBy=\S+', body)
                and re.search(r'(?m)^\s*Restart=(?:always|on-failure|on-abnormal)\s*$', body)
                and re.search(r'(?m)^\s*ExecStart=.*\bdocker\s+run\b', body)):
            return True
    return False


def firewall(view, port):
    text = view.executable
    ufw = [r'\bufw\s+(?:--force\s+)?enable\b', r'\bufw\s+default\s+(?:deny|reject)\s+incoming\b',
           r'\bufw\s+allow\s+(?:in\s+)?(?:.*?port\s+)?%d(?=/tcp\b|\s|$)' % port]
    if all(re.search(pattern, text, re.M) for pattern in ufw):
        return True
    return bool(re.search(r'\biptables\s+-P\s+INPUT\s+DROP', text) and
                re.search(r'\biptables\s+-[AI]\s+INPUT\b[^\n]*--dport\s+%d\b[^\n]*-j ACCEPT' % port, text))


def protected_publish(view):
    cmds = docker_runs(view)
    if re.search(r'\biptables\s+-[AI]\s+DOCKER-USER\b[^\n]*-j\s+(?:DROP|REJECT)', view.executable):
        return True
    for cmd in cmds:
        if re.search(r'--(?:network|net)(?:=|\s+)host\b', cmd):
            continue
        published = re.findall(r'(?:^|\s)(?:-p\s*|--publish(?:=|\s+))(\S+)', cmd)
        if not published or not all(p.startswith(("127.0.0.1:", "[::1]:")) for p in published):
            return False
    return bool(cmds)
