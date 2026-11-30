"""Run explicitly trusted test profiles on a copy of a reviewed snapshot."""

import io
import os
import re
import subprocess
import tarfile
import tempfile
import time

from .config import Problem
from .git_source import MAX_INDEX_BYTES, safe_path

PYTHON_PROGRAM = """
import os, sys, tarfile, unittest
with tarfile.open(fileobj=sys.stdin.buffer, mode='r|') as archive:
    archive.extractall('/tmp/project', filter='data')
os.chdir('/tmp/project')
sys.path.insert(0, '/tmp/project')
folder = 'tests' if os.path.isdir('tests') else '.'
suite = unittest.defaultTestLoader.discover(folder)
if not suite.countTestCases():
    raise SystemExit(2)
raise SystemExit(0 if unittest.TextTestRunner().run(suite).wasSuccessful() else 1)
"""
NODE_PROGRAM = "mkdir -p /tmp/project && tar -xf - -C /tmp/project && cd /tmp/project && exec node --test"
NODE_TEST = re.compile(
    r"(?:^|/)test(?:/.*|[-_].*|)\.(?:c|m)?js$|[._-](?:test|spec)\.(?:c|m)?js$|(?:^|/)test/.*\.(?:c|m)?js$"
)


def profile_for(settings, kind, source):
    if kind == "demo":
        return "fixture"
    for trusted_source, profile in settings.trusted_tests:
        same_source = (
            source == trusted_source
            if kind == "git"
            else os.path.normcase(source) == os.path.normcase(trusted_source)
        )
        if same_source:
            return profile
    return None


def archive_snapshot(files, profile):
    if profile == "node-test" and not any(NODE_TEST.search(path) for path in files):
        raise Problem(
            422,
            "no_test_files",
            "El índice no contiene archivos de prueba reconocidos por Node.",
        )
    buffer = io.BytesIO()
    total = 0
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        for path, text in files.items():
            safe_path(path)
            value = text.encode()
            total += len(value)
            if total > MAX_INDEX_BYTES + 64 * 1024:
                raise Problem(
                    422,
                    "sandbox_input_limit",
                    "El código aprobado supera el límite del sandbox.",
                )
            item = tarfile.TarInfo(path)
            item.size = len(value)
            item.mode = 0o600
            archive.addfile(item, io.BytesIO(value))
    return buffer.getvalue()


def run_tests(image, identifier, profile, payload):
    name = f"devagent-test-{identifier}"
    start = time.monotonic()
    allowed = {
        "PATH",
        "SYSTEMROOT",
        "WINDIR",
        "TEMP",
        "TMP",
        "COMSPEC",
        "PATHEXT",
        "USERPROFILE",
        "HOME",
        "LOCALAPPDATA",
        "APPDATA",
        "PROGRAMFILES",
    }
    env = {key: value for key, value in os.environ.items() if key.upper() in allowed}
    host = (
        "npipe:////./pipe/dockerDesktopLinuxEngine"
        if os.name == "nt"
        else "unix:///var/run/docker.sock"
    )
    with tempfile.TemporaryDirectory(prefix="devagent-docker-") as configuration:
        docker = ["docker", "--config", configuration, "--host", host]
        if not engine_ready(docker, env):
            return (
                "indeterminate",
                "Docker no está disponible. Iniciá Docker Desktop en modo Linux y reintentá; las pruebas no se ejecutaron.",
                None,
                round((time.monotonic() - start) * 1000),
            )
        return run_container(docker, env, image, name, profile, payload, start)


def engine_ready(docker, env):
    """A CLI connection failure also exits with 1; never report it as a failing suite."""
    try:
        probe = subprocess.run(
            [*docker, "version", "--format", "{{.Server.Version}}"],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=env,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return probe.returncode == 0 and bool(probe.stdout.strip())


def run_container(docker, env, image, name, profile, payload, start):
    entry = (
        ["/bin/sh", image, "-c", NODE_PROGRAM]
        if profile == "node-test"
        else ["python", image, "-I", "-B", "-c", PYTHON_PROGRAM]
    )
    args = [
        *docker,
        "run",
        "--rm",
        "--pull=never",
        "--name",
        name,
        "--network=none",
        "--ipc=none",
        "--read-only",
        "--log-driver=none",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges:true",
        "--pids-limit=48",
        "--memory=512m",
        "--memory-swap=512m",
        "--cpus=1",
        "--user=65534:65534",
        "--tmpfs",
        "/tmp:rw,noexec,nosuid,nodev,size=32m,mode=1777",
        "--interactive",
        "--entrypoint",
        *entry,
    ]
    status, summary, code = (
        "indeterminate",
        "Docker no pudo confirmar un resultado.",
        None,
    )
    try:
        run = subprocess.run(
            args,
            input=payload,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=env,
            timeout=30,
            check=False,
        )
        code = run.returncode
        if code == 0:
            status = "completed"
            summary = (
                "Pasaron las tres pruebas de la fixture."
                if profile == "fixture"
                else "La suite pasó sobre una copia del snapshot aprobado."
            )
        elif code == 1:
            status, summary = "failed", "La suite no pasó en el contenedor."
        elif code == 2 and profile != "node-test":
            summary = "El perfil de Python no encontró pruebas de unittest."
    except (OSError, subprocess.TimeoutExpired):
        try:
            subprocess.run(
                [*docker, "rm", "-f", name],
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            pass
    return status, summary, code, round((time.monotonic() - start) * 1000)
