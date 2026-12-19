"""Run with python -m hpc_pilot.api.workflows.demo; mock operations only, no network."""

from __future__ import annotations

import json
import secrets
import tempfile
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from hpc_pilot.api.operations import (
    AdministratorAuthenticator,
    AdministratorCredential,
    BackendIdentity,
    Classification,
    ExecutionContext,
    InputField,
    LocalAdministratorPolicy,
    Operation,
    OperationExecutor,
    Principal,
    ResourceGrant,
    credential_digest,
)
from hpc_pilot.api.operations.executor import require_backend_context, require_hook
from hpc_pilot.api.workflows import Workflow, WorkflowRunner, WorkflowStore
from hpc_pilot.rbac import Role


class MockBackend:
    username = "mock-admin"

    def __init__(self) -> None:
        self.effects: dict[str, bool] = {}
        self.writes = 0

    def identity(self, principal: Principal, cluster: str) -> BackendIdentity:
        return BackendIdentity(self.username, "dedicated_administrator", "mock-only-v1")

    def connect(self, context: ExecutionContext) -> MockBackend:
        require_backend_context(context)
        return self


def _set(client: MockBackend, arguments: Mapping[str, Any]) -> dict[str, Any]:
    require_hook("mock.resource.set", client, arguments, "execute")
    client.writes += 1
    client.effects[arguments["resource"]] = True
    return {"resource": arguments["resource"], "accepted": True}


def _verify(client: MockBackend, arguments: Mapping[str, Any]) -> bool:
    require_hook("mock.resource.set", client, arguments, "verify")
    return client.effects.get(arguments["resource"], False)


def _read(client: MockBackend, arguments: Mapping[str, Any]) -> dict[str, Any]:
    require_hook("mock.resource.read", client, arguments, "execute")
    return {"ready": client.effects.get(arguments["resource"], False)}


def demonstrate(directory: Path) -> dict[str, Any]:
    field = InputField("resource", str, max_length=32, pattern=r"[a-z0-9-]+")
    operations = (
        Operation(
            "mock.resource.set",
            1,
            (field,),
            Classification.WRITE,
            Role.ADMIN,
            "mock.write",
            "resource",
            "resource",
            True,
            _set,
            _verify,
        ),
        Operation(
            "mock.resource.read",
            1,
            (field,),
            Classification.READ,
            Role.ADMIN,
            "mock.read",
            "resource",
            "resource",
            False,
            _read,
        ),
    )
    credentials = [secrets.token_urlsafe(32), secrets.token_urlsafe(32)]
    grant = ResourceGrant("mock", "resource", frozenset({"test-1", "test-2"}))
    records = [
        AdministratorCredential(
            Principal(
                actor, Role.ADMIN, frozenset({"mock.read", "mock.write", "slurm.approve"}), (grant,)
            ),
            credential_digest(token),
            time.time() + 600,
        )
        for actor, token in zip(("requester", "reviewer"), credentials, strict=True)
    ]
    backend = MockBackend()
    executor = OperationExecutor(
        operations,
        authenticator=AdministratorAuthenticator(records),
        backend=backend,
        policy=LocalAdministratorPolicy(),
        audit=lambda result: None,
    )
    workflow = Workflow.parse(
        {
            "schema_version": 2,
            "name": "mock-demo",
            "revision": 1,
            "inputs": [{"name": "targets", "type": "string_list", "max_items": 2}],
            "steps": [
                {
                    "id": "targets",
                    "kind": "for_each",
                    "items": {"input": "targets"},
                    "as": "target",
                    "steps": [
                        {
                            "id": "set",
                            "operation": "mock.resource.set",
                            "args": {"resource": {"item": "target"}},
                        },
                        {
                            "id": "wait",
                            "kind": "wait_until",
                            "operation": "mock.resource.read",
                            "args": {"resource": {"item": "target"}},
                            "condition": {"path": ["ready"], "operator": "eq", "value": True},
                            "max_attempts": 2,
                            "timeout_seconds": 5,
                            "interval_seconds": 1,
                        },
                    ],
                }
            ],
        }
    )
    runner = WorkflowRunner(executor, WorkflowStore(directory), [workflow])
    inputs = {"targets": ["test-1", "test-2"]}
    preview = runner.run("mock-demo", inputs, credential=credentials[0], cluster="mock")
    preview_writes = backend.writes
    record = runner.run(
        "mock-demo", inputs, credential=credentials[0], cluster="mock", mode="apply"
    )
    for _ in range(2):
        pending = next(a for a in record["actions"] if a["state"] == "planned")
        runner.approve(record["run_id"], pending["spec"]["id"], credential=credentials[1])
        record = runner.run(
            "mock-demo",
            inputs,
            credential=credentials[0],
            cluster="mock",
            mode="apply",
            resume_run_id=record["run_id"],
        )
    return {
        "backend": "mock-only",
        "preview_status": preview["status"],
        "preview_writes": preview_writes,
        "apply_status": record["status"],
        "writes": backend.writes,
        "steps": [
            {"id": a["spec"]["id"], "state": a["state"], "data": a["result"]["data"]}
            for a in record["actions"]
        ],
    }


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="hpc-pilot-mock-workflow-") as directory:
        print(json.dumps(demonstrate(Path(directory)), indent=2))


if __name__ == "__main__":
    main()
