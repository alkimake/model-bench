"""Disposable Linux namespaces for untrusted code. Never fall back to host execution."""

import shutil
import subprocess
import tempfile
from functools import lru_cache
from pathlib import Path


@lru_cache
def go_root():
    return subprocess.check_output(["go", "env", "GOROOT"], text=True).strip()


def box(work, sock=None, *, go=False):
    if not shutil.which("bwrap"):
        raise RuntimeError("Install Bubblewrap (bwrap) for code execution on Linux.")
    argv = [
        "bwrap",
        "--unshare-all",
        "--unshare-user",
        "--die-with-parent",
        "--new-session",
        "--disable-userns",
        "--cap-drop",
        "ALL",
        "--clearenv",
        "--ro-bind",
        "/usr",
        "/usr",
        "--dev",
        "/dev",
        "--proc",
        "/proc",
        "--tmpfs",
        "/tmp",
        "--tmpfs",
        "/home",
        "--dir",
        "/home/test",
        "--dir",
        "/etc",
        "--bind",
        str(work),
        "/work",
        "--chdir",
        "/work",
    ]
    for name in ("bin", "lib", "lib64"):
        path = Path("/") / name
        if path.is_symlink():
            argv += ["--symlink", str(path.readlink()), str(path)]
        elif path.exists():
            argv += ["--ro-bind", str(path), str(path)]
    env = {
        "HOME": "/home/test",
        "USER": "test",
        "LANG": "C.UTF-8",
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "PYTHONDONTWRITEBYTECODE": "1",
        "TERM": "dumb",
        "NO_COLOR": "1",
    }
    if go:
        argv += ["--ro-bind", go_root(), "/opt/go"]
        env.update(
            GOROOT="/opt/go",
            GOTOOLCHAIN="local",
            GOPROXY="off",
            GOMAXPROCS="4",
            PATH="/opt/go/bin:" + env["PATH"],
        )
    if sock:
        argv += ["--ro-bind", str(sock), "/gateway.sock"]
        env.update(
            PI_CODING_AGENT_DIR="/home/test/.pi/agent", PI_SKIP_VERSION_CHECK="1", PI_OFFLINE="1"
        )
    for k, v in env.items():
        argv += ["--setenv", k, v]
    return argv


def put(work, files):
    for name, text in files.items():
        if Path(name).is_absolute() or ".." in Path(name).parts:
            raise ValueError("Invalid fixture path")
        path = work / name
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_text(text, encoding="utf-8")


def offline(files, cmd, timeout=90):
    with tempfile.TemporaryDirectory() as temp:
        work = Path(temp)
        put(work, files)
        try:
            p = subprocess.run(
                box(work, go="go.mod" in files) + ["/bin/bash", "-ec", cmd],
                check=False,
                capture_output=True,
                text=True,
                errors="replace",
                timeout=timeout,
            )
        except subprocess.TimeoutExpired:
            return 124, "Test timeout"
        if p.returncode and p.stderr.startswith("bwrap:"):
            raise RuntimeError(p.stderr.strip())
        return p.returncode, (p.stdout + p.stderr)[-2500:]
