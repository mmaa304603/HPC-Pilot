"""Single-host SQLite journal and persistent resource reservations.

Local flock protects each run from concurrent workers and is released by the OS
on process death. Resource reservations do not expire: uncertain writes must not
be made concurrent by a lease timeout. Use one private local store per cluster set.
"""

from __future__ import annotations

import fcntl
import json
import os
import sqlite3
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from hpc_pilot.api.workflows.model import WorkflowError, digest, encode


def run_id_valid(run_id: str) -> None:
    if (
        type(run_id) is not str
        or len(run_id) != 32
        or any(c not in "0123456789abcdef" for c in run_id)
    ):
        raise WorkflowError("invalid_run_id")


class WorkflowStore:
    """Host-owned store; no caller-selected paths or SQL are exposed to tools."""

    def __init__(self, directory: str | Path) -> None:
        self.directory = Path(directory).absolute()
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        info = self.directory.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise ValueError("Workflow store requires a private, owned local directory.")
        self.path = self.directory / "workflows.sqlite3"
        fd = os.open(self.path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise ValueError("Workflow database must be private and owned.")
        finally:
            os.close(fd)
        with self._connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS metadata (version INTEGER NOT NULL);
                INSERT INTO metadata SELECT 1 WHERE NOT EXISTS (SELECT 1 FROM metadata);
                CREATE TABLE IF NOT EXISTS runs (
                    id TEXT PRIMARY KEY, body TEXT NOT NULL, checksum TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS resources (
                    cluster TEXT NOT NULL, kind TEXT NOT NULL, resource TEXT NOT NULL,
                    run_id TEXT NOT NULL REFERENCES runs(id),
                    PRIMARY KEY (cluster, kind, resource)
                );
            """)
            if db.execute("SELECT version FROM metadata").fetchall() != [(1,)]:
                raise WorkflowError("unsupported_store_version")

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path, timeout=5)
        try:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA synchronous=FULL")
            with db:
                yield db
        finally:
            db.close()

    @contextmanager
    def claim(self, run_id: str) -> Iterator[None]:
        run_id_valid(run_id)
        fd = os.open(
            self.directory / f"{run_id}.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600
        )
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise WorkflowError("workflow_busy") from None
            yield
        finally:
            os.close(fd)
        # Do not unlink: that would allow contenders to lock different inodes.

    def create(self, record: dict[str, Any]) -> None:
        run_id_valid(record["run_id"])
        with self._connect() as db:
            db.execute(
                "INSERT INTO runs VALUES (?, ?, ?)",
                (record["run_id"], encode(record), digest(record)),
            )

    def load(self, run_id: str) -> dict[str, Any]:
        run_id_valid(run_id)
        with self._connect() as db:
            row = db.execute("SELECT body, checksum FROM runs WHERE id=?", (run_id,)).fetchone()
        if row is None:
            raise WorkflowError("workflow_not_found")
        try:
            if len(row[0].encode()) > 16 * 1024 * 1024:
                raise ValueError("too large")
            record = json.loads(row[0])
            if type(record) is not dict or record["run_id"] != run_id or digest(record) != row[1]:
                raise ValueError("corrupt")
        except (ValueError, KeyError, TypeError):
            raise WorkflowError("workflow_state_corrupt") from None
        return dict(record)

    def save(self, record: dict[str, Any], *, release: bool = False) -> None:
        encoded = encode(record)
        if len(encoded.encode()) > 16 * 1024 * 1024:
            raise WorkflowError("workflow_state_too_large")
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if (
                db.execute(
                    "UPDATE runs SET body=?, checksum=? WHERE id=?",
                    (encoded, digest(record), record["run_id"]),
                ).rowcount
                != 1
            ):
                raise WorkflowError("workflow_not_found")
            if release:
                db.execute("DELETE FROM resources WHERE run_id=?", (record["run_id"],))

    def reserve(self, run_id: str, resources: list[tuple[str, str, str]]) -> None:
        """All-or-none reservations avoid deadlock and persist across interruption."""
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            for cluster, kind, resource in sorted(set(resources)):
                owner = db.execute(
                    "SELECT run_id FROM resources WHERE cluster=? AND kind=? AND resource=?",
                    (cluster, kind, resource),
                ).fetchone()
                if owner is not None and owner[0] != run_id:
                    raise WorkflowError("resource_conflict")
                db.execute(
                    "INSERT OR IGNORE INTO resources VALUES (?, ?, ?, ?)",
                    (cluster, kind, resource, run_id),
                )
