"""Single-process durable queue with ownership, idempotency, retention, and recovery."""

from __future__ import annotations

import fcntl
import hashlib
import json
import re
import shutil
import sqlite3
import threading
import time
import uuid

from hpc_pilot.api.spack_server.models import Concretization, ServiceError


class Operations:
    def __init__(self, settings, backend):
        self.settings, self.backend = settings, backend
        self.audit_lock = threading.Lock()
        self.lock = threading.RLock()
        self.wake = threading.Condition(self.lock)
        self.stop = False
        self.running = {}
        self.process_lock = (settings.state_dir / "service.lock").open("a")
        try:
            fcntl.flock(self.process_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.process_lock.close()
            raise RuntimeError(
                "Only one Spack service process may use this state directory."
            ) from None
        self.db = sqlite3.connect(
            settings.state_dir / "operations.sqlite3", check_same_thread=False
        )
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("""CREATE TABLE IF NOT EXISTS operations (
            id TEXT PRIMARY KEY, owner TEXT NOT NULL, key TEXT NOT NULL, digest TEXT NOT NULL,
            profile TEXT NOT NULL, revision TEXT NOT NULL, request TEXT NOT NULL,
            status TEXT NOT NULL, created REAL NOT NULL, updated REAL NOT NULL,
            expires REAL NOT NULL, result TEXT, error TEXT, UNIQUE(owner, key))""")
        self.db.execute("""CREATE TABLE IF NOT EXISTS artifacts (
            operation TEXT NOT NULL, kind TEXT NOT NULL, data BLOB NOT NULL, digest TEXT NOT NULL,
            PRIMARY KEY(operation, kind))""")
        self.db.execute(
            "UPDATE operations SET status='failed', error='interrupted', updated=? "
            "WHERE status IN ('queued','running')",
            (time.time(),),
        )
        self.db.commit()
        self.workspaces = settings.state_dir / "workspaces"
        self.workspaces.mkdir(mode=0o700, exist_ok=True)
        for path in self.workspaces.iterdir():
            if re.fullmatch(r"[a-f0-9]{32}", path.name) and not path.is_symlink():
                shutil.rmtree(path)
        self.threads = [
            threading.Thread(target=self.worker, name=f"spack-worker-{i}")
            for i in range(settings.concurrency)
        ]
        for thread in self.threads:
            thread.start()

    def audit(self, **fields):
        """Serialize bounded audit segments alongside the operation database."""
        path = self.settings.state_dir / "audit.jsonl"
        with self.audit_lock:
            if path.exists() and path.stat().st_size > 10 * 1024 * 1024:
                path.replace(path.with_suffix(".previous"))
            with path.open("a") as stream:
                stream.write(json.dumps({"timestamp": time.time(), **fields}) + "\n")

    def expire(self):
        now = time.time()
        self.db.execute(
            "DELETE FROM artifacts WHERE operation IN "
            "(SELECT id FROM operations WHERE expires<? AND status NOT IN ('queued','running'))",
            (now,),
        )
        self.db.execute(
            "UPDATE operations SET status='expired', result=NULL, error=NULL "
            "WHERE expires<? AND status NOT IN ('queued','running')",
            (now,),
        )
        self.db.execute(
            "DELETE FROM operations WHERE status='expired' AND expires<?",
            (now - self.settings.retention_seconds,),
        )
        self.db.commit()

    def submit(self, principal, profile, request, key):
        serialized = request.model_dump_json()
        digest = hashlib.sha256(serialized.encode()).hexdigest()
        with self.wake:
            self.expire()
            existing = self.db.execute(
                "SELECT id,digest FROM operations WHERE owner=? AND key=?", (principal.name, key)
            ).fetchone()
            if existing:
                if existing[1] != digest:
                    raise ServiceError(
                        409, "idempotency_conflict", "Key was used with a different request."
                    )
                return self.get(existing[0], principal)
            total = self.db.execute("SELECT COUNT(*) FROM operations").fetchone()[0]
            active = self.db.execute(
                "SELECT COUNT(*) FROM operations WHERE status IN ('queued','running')"
            ).fetchone()[0]
            owned = self.db.execute(
                "SELECT COUNT(*) FROM operations WHERE owner=? AND status IN ('queued','running')",
                (principal.name,),
            ).fetchone()[0]
            if (
                total >= self.settings.max_operations
                or active >= self.settings.queue_limit
                or owned >= self.settings.per_user_limit
            ):
                raise ServiceError(429, "queue_full", "Operation quota reached; retry later.")
            operation_id, now = uuid.uuid4().hex, time.time()
            self.audit(
                action="submit",
                actor=principal.name,
                operation_id=operation_id,
                profile_id=request.profile_id,
                profile_revision=profile.revision,
            )
            self.db.execute(
                "INSERT INTO operations VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    operation_id,
                    principal.name,
                    key,
                    digest,
                    request.profile_id,
                    profile.revision,
                    serialized,
                    "queued",
                    now,
                    now,
                    now + self.settings.retention_seconds,
                    None,
                    None,
                ),
            )
            self.db.commit()
            self.wake.notify_all()
            return self.get(operation_id, principal)

    def get(self, operation_id, principal):
        with self.lock:
            if not re.fullmatch(r"[a-f0-9]{32}", operation_id):
                raise ServiceError(404, "not_found", "Operation is unavailable.")
            self.expire()
            row = self.db.execute(
                "SELECT owner,profile,status,created,updated,expires,error,revision "
                "FROM operations WHERE id=?",
                (operation_id,),
            ).fetchone()
            if row is None or row[0] != principal.name or row[1] not in principal.profiles:
                raise ServiceError(404, "not_found", "Operation is unavailable.")
            return {
                "operation_id": operation_id,
                "profile_id": row[1],
                "status": row[2],
                "created_at": row[3],
                "updated_at": row[4],
                "expires_at": row[5],
                "error": {"code": row[6]} if row[6] else None,
                "profile_revision": row[7],
                "status_url": "/v1/spack/operations/" + operation_id,
            }

    def result(self, operation_id, principal):
        with self.lock:
            result = self.get(operation_id, principal)
            if result["status"] != "succeeded":
                raise ServiceError(409, "result_unavailable", "Operation has no successful result.")
            result["result"] = json.loads(
                self.db.execute(
                    "SELECT result FROM operations WHERE id=?", (operation_id,)
                ).fetchone()[0]
            )
            return result

    def artifact(self, operation_id, principal, kind):
        with self.lock:
            self.get(operation_id, principal)
            if not principal.artifacts:
                raise ServiceError(
                    403, "forbidden", "Artifact access is not enabled for this identity."
                )
            if kind not in ("manifest", "lockfile", "diagnostics"):
                raise ServiceError(404, "not_found", "Artifact is unavailable.")
            row = self.db.execute(
                "SELECT data,digest FROM artifacts WHERE operation=? AND kind=?",
                (operation_id, kind),
            ).fetchone()
            if row is None:
                raise ServiceError(409, "artifact_unavailable", "Artifact is not available.")
            return bytes(row[0]), row[1]

    def cancel(self, operation_id, principal):
        with self.wake:
            current = self.get(operation_id, principal)
            if current["status"] == "running":
                self.running[operation_id].set()
            elif current["status"] == "queued":
                self.db.execute(
                    "UPDATE operations SET status='cancelled',updated=? WHERE id=?",
                    (time.time(), operation_id),
                )
                self.db.commit()
            elif current["status"] != "cancelled":
                raise ServiceError(
                    409, "invalid_state", "Only pending operations can be cancelled."
                )
            self.audit(action="cancel", actor=principal.name, operation_id=operation_id)
            return self.get(operation_id, principal)

    def worker(self):
        while True:
            with self.wake:
                self.expire()
                if self.stop:
                    return
                row = self.db.execute(
                    "SELECT id,profile,request,owner FROM operations "
                    "WHERE status='queued' ORDER BY created LIMIT 1"
                ).fetchone()
                if row is None:
                    self.wake.wait(1)
                    continue
                operation_id, profile_id, payload, owner = row
                cancel = self.running[operation_id] = threading.Event()
                self.db.execute(
                    "UPDATE operations SET status='running',updated=? WHERE id=?",
                    (time.time(), operation_id),
                )
                self.db.commit()
            workspace = self.workspaces / operation_id
            started = time.monotonic()
            timed_out = threading.Event()

            def deadline(timed_out=timed_out, cancel=cancel):
                timed_out.set()
                cancel.set()

            timer = threading.Timer(self.settings.timeout_seconds, deadline)
            timer.start()
            result, artifacts, error = None, {}, None
            status = "failed"
            try:
                workspace.mkdir(mode=0o700)
                request = Concretization.model_validate_json(payload)
                result = self.backend.concretize(
                    workspace, self.settings.profiles[profile_id], request, cancel
                )
                if not cancel.is_set():
                    for kind, name in (("manifest", "spack.yaml"), ("lockfile", "spack.lock")):
                        path = workspace / name
                        if path.is_symlink() or path.stat().st_size > self.settings.output_bytes:
                            raise ServiceError(
                                503, "artifact_limit", "Invalid or oversized artifact."
                            )
                        artifacts[kind] = path.read_bytes()
                    if (
                        hashlib.sha256(artifacts["lockfile"]).hexdigest()
                        != result["lockfile_sha256"]
                    ):
                        raise ServiceError(
                            503, "artifact_mismatch", "Artifact changed during publication."
                        )
                    status = "succeeded"
            except ServiceError as exc:
                error = exc.code
            except Exception:
                error = "backend_failure"
            finally:
                timer.cancel()
                timer.join()
                shutil.rmtree(workspace, ignore_errors=True)
            with self.wake:
                if cancel.is_set():
                    status = "failed" if timed_out.is_set() else "cancelled"
                    error = "timeout" if timed_out.is_set() else "cancelled"
                if status != "succeeded":
                    artifacts, result = {}, None
                artifacts["diagnostics"] = json.dumps(
                    {
                        "operation_id": operation_id,
                        "status": status,
                        "error_code": error,
                        "duration_seconds": round(time.monotonic() - started, 3),
                    }
                ).encode()
                try:
                    self.audit(
                        action="complete",
                        actor=owner,
                        operation_id=operation_id,
                        status=status,
                        error_code=error,
                        lockfile_sha256=(result or {}).get("lockfile_sha256"),
                    )
                except OSError:
                    status, error, result, artifacts = "failed", "audit_unavailable", None, {}
                for kind, data in artifacts.items():
                    self.db.execute(
                        "INSERT INTO artifacts VALUES (?,?,?,?)",
                        (operation_id, kind, data, hashlib.sha256(data).hexdigest()),
                    )
                now = time.time()
                self.db.execute(
                    "UPDATE operations SET status=?,updated=?,expires=?,result=?,error=? "
                    "WHERE id=?",
                    (
                        status,
                        now,
                        now + self.settings.retention_seconds,
                        json.dumps(result) if result else None,
                        error,
                        operation_id,
                    ),
                )
                self.db.commit()
                del self.running[operation_id]

    def close(self):
        with self.wake:
            self.stop = True
            for cancel in self.running.values():
                cancel.set()
            self.wake.notify_all()
        for thread in self.threads:
            thread.join()
        self.db.close()
        self.process_lock.close()
