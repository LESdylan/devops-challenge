"""Run a command, keep its output and how long it took."""
import subprocess
import time
from dataclasses import dataclass


@dataclass
class Result:
    returncode: int
    stdout: str
    stderr: str
    seconds: float

    @property
    def ok(self):
        return self.returncode == 0

    @property
    def output(self):
        return self.stdout + self.stderr


def run(cmd, cwd=None, env=None, timeout=600, check=False, stdin=None):
    """Run `cmd` (a list). Never raises on a non-zero exit unless `check`."""
    start = time.monotonic()
    try:
        proc = subprocess.run(
            [str(c) for c in cmd], cwd=cwd, env=env, input=stdin,
            capture_output=True, text=True, timeout=timeout,
        )
        code, out, err = proc.returncode, proc.stdout, proc.stderr
    except subprocess.TimeoutExpired as exc:
        code = 124
        out = exc.stdout.decode() if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        err = "timeout after %ss" % timeout
    result = Result(code, out, err, time.monotonic() - start)
    if check and not result.ok:
        raise AssertionError("%s failed (%d):\n%s" % (" ".join(map(str, cmd)), code, result.output[-4000:]))
    return result
