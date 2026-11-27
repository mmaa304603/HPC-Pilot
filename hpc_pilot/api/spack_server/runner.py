"""Bounded local execution with process-group cancellation and output limits."""

from __future__ import annotations

import contextlib
import os
import selectors
import signal
import subprocess
import sys
import time
from pathlib import Path

from hpc_pilot.api.spack_server.models import ServiceError


def run(settings, argv, workspace, cancel, *, timeout=None):
    environment = {
        "PATH": settings.executable_path,
        "SPACK_PYTHON": str(settings.spack_python),
        "HOME": str(workspace),
        "TMPDIR": str(workspace),
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "PYTHONNOUSERSITE": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
        "SPACK_DISABLE_LOCAL_CONFIG": "true",
        "SPACK_USER_CACHE_PATH": str(workspace / "cache"),
    }
    duration = timeout or settings.timeout_seconds
    command = [
        sys.executable,
        str(Path(__file__).with_name("_limit_exec.py")),
        str(settings.memory_mb * 1024 * 1024),
        str(duration + 1),
        str(settings.workspace_mb * 1024 * 1024),
        str(settings.executable),
        *argv,
    ]
    process = None
    selector = selectors.DefaultSelector()
    chunks = {"stdout": bytearray(), "stderr": bytearray()}
    started = time.monotonic()
    try:
        process = subprocess.Popen(
            command,
            cwd=workspace,
            env=environment,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
        )
        for stream, name in ((process.stdout, "stdout"), (process.stderr, "stderr")):
            os.set_blocking(stream.fileno(), False)
            selector.register(stream, selectors.EVENT_READ, name)
        next_disk_check = 0
        while selector.get_map() or process.poll() is None:
            now = time.monotonic()
            if cancel.is_set():
                raise ServiceError(409, "cancelled", "Operation cancelled.")
            if now - started > duration:
                raise ServiceError(503, "timeout", "Spack exceeded its execution limit.")
            if now >= next_disk_check:
                total = sum(p.lstat().st_size for p in workspace.rglob("*") if p.is_file())
                if total > settings.workspace_mb * 1024 * 1024:
                    raise ServiceError(503, "disk_limit", "Spack exceeded its workspace limit.")
                next_disk_check = now + 0.2
            for key, _ in selector.select(0.05):
                block = os.read(key.fileobj.fileno(), 65536)
                if not block:
                    selector.unregister(key.fileobj)
                    continue
                chunks[key.data].extend(block)
                if sum(map(len, chunks.values())) > settings.output_bytes:
                    raise ServiceError(503, "output_limit", "Spack exceeded its output limit.")
        if process.wait() != 0:
            # Raw recipe/solver output can contain paths, credentials, and untrusted text.
            raise ServiceError(
                422, "spack_failed", "Spack could not complete the request under this profile."
            )
        return chunks["stdout"].decode("utf-8", errors="strict")
    except (OSError, UnicodeError):
        raise ServiceError(503, "backend_unavailable", "Spack backend is unavailable.") from None
    finally:
        if process is not None:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGKILL)
            process.wait()
            process.stdout.close()
            process.stderr.close()
        selector.close()
