"""Run a NoCloud guest and observe it through serial and loopback forwards."""
import base64
import contextlib
import fcntl
import http.client
import json
import os
import platform
import shutil
import socket
import subprocess
import tempfile
import time
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

from lib.sh import run
from lib.subject import CACHE_DIR

IMAGE = "noble-server-cloudimg-amd64.img"
URL = "https://cloud-images.ubuntu.com/noble/current/" + IMAGE
EXPECTED = b"hello from intern-task"


def unavailable():
    if platform.system() != "Linux":
        return "VM tests need Linux with /dev/kvm, found " + platform.system()
    if platform.machine() != "x86_64":
        return "The amd64 guest needs an x86_64 KVM host, found " + platform.machine()
    try:
        with open("/dev/kvm", "rb+", buffering=0) as kvm:
            os.close(fcntl.ioctl(kvm, 0xAE01, 0))  # KVM_CREATE_VM
    except OSError as exc:
        return "Cannot create a VM with /dev/kvm: " + str(exc)
    missing = [cmd for cmd in ("qemu-system-x86_64", "qemu-img", "cloud-localds") if not shutil.which(cmd)]
    if missing:
        return "Missing VM tools: " + ", ".join(missing)
    return ""


def ec2_bytes(key, value):
    if key == "user_data_base64":
        return base64.b64decode(b"".join(value.encode().split()), validate=True)
    assert key == "user_data", "Unknown EC2 bootstrap attribute %r" % key
    return value.encode("utf-8")


def cached_image(slug):
    directory = (CACHE_DIR / "images").resolve()
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / IMAGE
    lock = os.open(directory, os.O_RDONLY)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if not target.is_file():
            with tempfile.NamedTemporaryFile(dir=directory, prefix=slug, delete=False) as out:
                partial = Path(out.name)
                try:
                    with urllib.request.urlopen(URL, timeout=90) as response:
                        shutil.copyfileobj(response, out)
                    out.flush()
                    partial.replace(target)
                finally:
                    partial.unlink(missing_ok=True)
        return target
    finally:
        os.close(lock)


# This program runs only in the guest. Keep the vendor script independent of user-data.
GUEST = r'''import http.client
import json
import pwd
import subprocess
import sys
import time
from pathlib import Path

marker, port = sys.argv[1:]
flag = Path("/var/lib/itt-probe-reboot")
boot = 2 if flag.exists() else 1


def report(record):
    with open("/dev/ttyS0", "w") as console:
        console.write("\n" + marker + " " + json.dumps(record) + "\n")


def decoy_local():
    for _ in range(5):
        conn = http.client.HTTPConnection("127.0.0.1", int(port), timeout=1)
        try:
            conn.request("GET", "/")
            return conn.getresponse().status == 200
        except (OSError, http.client.HTTPException):
            time.sleep(0.5)
        finally:
            conn.close()
    return False


def sudoers():
    users = []
    for user in pwd.getpwall():
        if user.pw_uid < 1000 or user.pw_name == "nobody":
            continue
        if not user.pw_shell or user.pw_shell.split("/")[-1] in ("false", "nologin"):
            continue
        if subprocess.run(["sudo", "-u", user.pw_name, "--", "sudo", "-n", "true"]).returncode == 0:
            users.append(user.pw_name)
    return users


subprocess.run(["cloud-init", "status", "--wait"])
result = subprocess.run(["cloud-init", "status", "--format", "json"], capture_output=True, text=True)
try:
    status = json.loads(result.stdout)
except ValueError:
    status = {"errors": [result.stdout, result.stderr]}
report(dict(boot=boot, cloud_init=status, sudoers=sudoers(), decoy_local=decoy_local()))
if boot == 1:
    time.sleep(45)
    flag.touch()
    report({"rebooting": True})
    subprocess.run(["systemctl", "reboot"], check=True)
'''


def unit(command, extra=""):
    return ("[Unit]\nDescription=Intern task VM observer\n[Service]\n" + extra + "ExecStart=" + command
            + "\nStandardError=journal+console\n[Install]\nWantedBy=multi-user.target\n")


def vendor_script(marker, port):
    """A shell script, not cloud-config: user-data would override cloud-config keys, never a vendor script."""
    probe = "/usr/local/lib/itt-probe.py"
    units = "/etc/systemd/system/"
    decoy = "/usr/bin/python3 -m http.server %d --bind 0.0.0.0 --directory /run/itt-decoy" % port
    files = {
        probe: GUEST,
        units + "itt-decoy.service": unit(decoy, "RuntimeDirectory=itt-decoy\n"),
        units + "itt-probe.service": unit("/usr/bin/python3 %s %s %d" % (probe, marker, port)),
    }
    script = "#!/bin/sh\nset -eu\n"
    for path, content in files.items():
        script += "cat > %s <<'ITT_FILE'\n%sITT_FILE\n" % (path, content)
    return script + ("systemctl daemon-reload\nsystemctl enable itt-decoy.service itt-probe.service\n"
                     "systemctl --no-block start itt-decoy.service itt-probe.service\n")


def prepare(directory, slug, raw, marker, decoy):
    base = cached_image(slug)
    run(["qemu-img", "create", "-f", "qcow2", "-F", "qcow2", "-b", base, "overlay.qcow2"], cwd=directory, check=True)
    run(["qemu-img", "resize", "overlay.qcow2", "12G"], cwd=directory, check=True)
    (directory / "user-data").write_bytes(raw)
    (directory / "meta-data").write_text("instance-id: %s\nlocal-hostname: itt-guest\n" % marker.lower())
    (directory / "vendor-data").write_text(vendor_script(marker, decoy))
    args = ["cloud-localds", "--vendor-data", "vendor-data", "seed.img", "user-data", "meta-data"]
    result = run(args, cwd=directory)
    if result.ok:
        return
    if "vendor-data" not in result.output or not shutil.which("genisoimage"):
        raise AssertionError("Could not build NoCloud seed: " + result.output[-2000:])
    # Older cloud-localds has no --vendor-data option. Use its ISO backend directly.
    run(["genisoimage", "-output", "seed.img", "-volid", "cidata", "-joliet", "-rock",
         "user-data", "meta-data", "vendor-data"], cwd=directory, check=True)


def forwards(guest_ports):
    with contextlib.ExitStack() as stack:
        ports = []
        for guest in guest_ports:
            sock = stack.enter_context(socket.socket())
            sock.bind(("127.0.0.1", 0))
            ports.append((sock.getsockname()[1], guest))
        return ports


def qemu_args(slug, ports):
    rules = ["hostfwd=tcp:127.0.0.1:%d-:%d" % pair for pair in ports]
    return ["qemu-system-x86_64", "-name", "itt-" + slug, "-enable-kvm", "-cpu", "host",
            "-m", "2048", "-smp", "2", "-display", "none", "-monitor", "none",
            "-serial", "file:console.log", "-pidfile", "qemu.pid",
            "-drive", "file=overlay.qcow2,if=virtio,format=qcow2",
            "-drive", "file=seed.img,if=virtio,format=raw,readonly=on",
            "-netdev", ",".join(["user", "id=n0"] + rules), "-device", "virtio-net-pci,netdev=n0"]


def record(line, marker):
    prefix = marker.encode() + b" "
    if line.startswith(prefix):
        data = json.loads(line[len(prefix):])
        assert isinstance(data, dict), "Expected a JSON object in probe record"
        return data
    return {}


def wait_for(console, proc, marker, key, value, deadline):
    while time.monotonic() < deadline:
        pos = console.tell()
        line = console.readline(65536)
        if line.endswith(b"\n"):
            data = record(line, marker)
            if data.get(key) == value:
                return data
        elif len(line) < 65536:
            console.seek(pos)
            assert proc.poll() is None, "QEMU exited with code %s waiting for %s=%s" % (proc.returncode, key, value)
            time.sleep(0.1)
    raise AssertionError("Timed out waiting for %s=%s from itt-probe.service" % (key, value))


@dataclass
class Reply:
    status: int = 0
    body: bytes = b""
    error: str = ""

    def app_ok(self):
        return self.status == 200 and self.body.rstrip(b"\r\n") == EXPECTED


def http_get(port, body, timeout):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        conn.request("GET", "/")
        response = conn.getresponse()
        return Reply(response.status, response.read(256) if body else b"")
    except (OSError, http.client.HTTPException) as exc:
        return Reply(error=str(exc))
    finally:
        conn.close()


def app_reply(port, seconds):
    deadline = time.monotonic() + seconds
    while True:
        reply = http_get(port, True, max(0.1, min(2, deadline - time.monotonic())))
        if reply.app_ok() or time.monotonic() >= deadline:
            return reply
        time.sleep(min(0.5, deadline - time.monotonic()) if time.monotonic() < deadline else 0)


def banner(port):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=2) as sock:
            return bool(sock.recv(255))
    except OSError:
        return False


def tail(path):
    if not path.exists():
        return "(no log yet)"
    with path.open("rb") as stream:
        stream.seek(max(0, stream.seek(0, os.SEEK_END) - 4000))
        return stream.read().decode(errors="replace") or "(empty log)"


@dataclass
class Observation:
    first: dict = field(default_factory=dict)
    first_app: Reply = field(default_factory=Reply)
    second_app: Reply = field(default_factory=Reply)
    decoy: Reply = field(default_factory=Reply)
    ssh_reachable: bool = False


def measure(obs, proc, console, marker, ports, start, metrics):
    def wait(key, value, deadline):
        return wait_for(console, proc, marker, key, value, deadline)

    obs.first = wait("boot", 1, start + 900)
    metrics.record("vm_bootstrap_seconds", time.monotonic() - start, "s")
    app, decoy, ssh = [host for host, guest in ports]
    obs.decoy = http_get(decoy, False, 2)
    obs.ssh_reachable = banner(ssh)
    metrics.record("vm_ssh_reachable", obs.ssh_reachable, "bool")
    obs.first_app = app_reply(app, 30)
    deadline = time.monotonic() + 300
    wait("rebooting", True, deadline)
    restart = time.monotonic()
    wait("boot", 2, deadline)
    metrics.record("vm_reboot_seconds", time.monotonic() - restart, "s")
    obs.second_app = app_reply(app, 60)


def observe(obs, directory, slug, raw, port, marker, metrics):
    assert 1 <= port <= 65535, "Invalid application TCP port %r" % port
    decoy = 18443 if port != 18443 else 18444
    prepare(directory, slug, raw, marker, decoy)
    ports = forwards([port, decoy, 22])
    with (directory / "console.log").open("w+b") as console, (directory / "qemu.log").open("wb") as err:
        start = time.monotonic()
        proc = subprocess.Popen(qemu_args(slug, ports), cwd=directory, stdin=subprocess.DEVNULL,
                                stdout=err, stderr=err)
        try:
            measure(obs, proc, console, marker, ports, start, metrics)
        finally:
            proc.kill()
            proc.wait()
