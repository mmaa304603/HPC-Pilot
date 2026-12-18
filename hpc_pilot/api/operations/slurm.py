"""Small typed Slurm operation catalog and dedicated administrator backend."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any

from hpc_pilot.api.clients import make_slurm_client
from hpc_pilot.api.config import service_url
from hpc_pilot.api.operations.contracts import (
    BackendIdentity,
    Classification,
    ExecutionContext,
    InputField,
    Operation,
    OperationError,
    Principal,
)
from hpc_pilot.api.operations.executor import require_backend_context, require_hook
from hpc_pilot.api.slurm import SlurmClient, version_setting
from hpc_pilot.rbac import Role


@dataclass(frozen=True)
class AdministratorBackendConfig:
    """Trusted host settings, separate from caller-selected legacy client YAML."""

    url: str
    username: str
    credentials_file: str
    scheduler_api_version: str = "auto"
    accounting_api_version: str = "auto"
    timeout: float = 10.0

    def __post_init__(self) -> None:
        object.__setattr__(self, "url", service_url(self.url))
        if (
            not self.username
            or self.username in ("root", "slurm", "slurmrestd")
            or any(c.isspace() or ord(c) < 32 for c in self.username)
            or not Path(self.credentials_file).is_absolute()
            or type(self.timeout) not in (int, float)
            or not 0 < self.timeout <= 60
        ):
            raise ValueError("Use an explicit dedicated administrator and private credential file.")
        version_setting(self.scheduler_api_version)
        version_setting(self.accounting_api_version)


class AdministratorSlurmBackend:
    """No local token issuance, environment override, caller URL or identity override.

    The site must provision the named account's native administrative authority;
    the configured identity is not evidence of its actual native privileges.
    """

    def __init__(self, clusters: Mapping[str, AdministratorBackendConfig]) -> None:
        if not clusters or any(
            type(config) is not AdministratorBackendConfig for config in clusters.values()
        ):
            raise ValueError("Explicit administrator backend bindings are required.")
        self._clusters = MappingProxyType(dict(clusters))

    def identity(self, principal: Principal, cluster: str) -> BackendIdentity:
        config = self._clusters.get(cluster)
        if config is None:
            raise OperationError("cluster_unavailable")
        digest = hashlib.sha256(json.dumps(asdict(config), sort_keys=True).encode()).hexdigest()
        return BackendIdentity(config.username, "dedicated_administrator", digest)

    def connect(self, context: ExecutionContext) -> SlurmClient:
        require_backend_context(context)
        if context.backend != self.identity(context.principal, context.scope.cluster):
            raise OperationError("backend_identity_mismatch")
        config = self._clusters[context.scope.cluster]
        return make_slurm_client(
            {
                "url": config.url,
                "user": config.username,
                "credentials_file": config.credentials_file,
                "allow_local_token": False,
                "scheduler_api_version": config.scheduler_api_version,
                "accounting_api_version": config.accounting_api_version,
                "timeout": config.timeout,
            },
            environ={},
        )


def _node(client: SlurmClient, name: str) -> dict[str, Any]:
    response = client.query("nodes", name)
    nodes = response.get("nodes")
    if (
        type(nodes) is not list
        or len(nodes) != 1
        or type(nodes[0]) is not dict
        or nodes[0].get("name") != name
    ):
        raise OperationError("invalid_node_response")
    node = nodes[0]
    state = node.get("state")
    reason = node.get("reason")
    if (
        type(state) is not list
        or len(state) > 32
        or any(type(s) is not str or not 1 <= len(s) <= 64 for s in state)
        or (reason is not None and (type(reason) is not str or len(reason) > 1024))
    ):
        raise OperationError("invalid_node_response")
    return {"node": name, "state": state, "reason": reason}


def _inspect(client: SlurmClient, arguments: Mapping[str, Any]) -> dict[str, Any]:
    require_hook("slurm.node.inspect", client, arguments, "execute")
    return _node(client, arguments["node"])


def _drain(client: SlurmClient, arguments: Mapping[str, Any]) -> dict[str, Any]:
    require_hook("slurm.node.drain", client, arguments, "execute")
    client.update_node(arguments["node"], {"state": ["DRAIN"], "reason": arguments["reason"]})
    # Native acknowledgement alone is not postcondition verification.
    return {"node": arguments["node"], "requested_state": "DRAIN"}


def _verify_drain(client: SlurmClient, arguments: Mapping[str, Any]) -> bool:
    require_hook("slurm.node.drain", client, arguments, "verify")
    node = _node(client, arguments["node"])
    return "DRAIN" in node["state"] and node["reason"] == arguments["reason"]


def slurm_operations() -> tuple[Operation, ...]:
    """Registration is trusted code; no caller-supplied plugins or hook imports."""
    node = InputField("node", str, max_length=128, pattern=r"[A-Za-z0-9][A-Za-z0-9_.-]*")
    return (
        Operation(
            "slurm.node.inspect",
            1,
            (node,),
            Classification.READ,
            Role.ADMIN,
            "slurm.node.read",
            "node",
            "node",
            False,
            _inspect,
        ),
        Operation(
            "slurm.node.drain",
            1,
            (node, InputField("reason", str, max_length=256)),
            Classification.WRITE,
            Role.ADMIN,
            "slurm.node.drain",
            "node",
            "node",
            True,
            _drain,
            _verify_drain,
        ),
    )
