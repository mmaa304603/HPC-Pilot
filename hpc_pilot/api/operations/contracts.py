"""Shared contracts for trusted operations; no transport or agent dependencies."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Protocol, cast

from hpc_pilot.rbac import Role


class OperationError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class ResourceGrant:
    cluster: str
    kind: str
    identifiers: frozenset[str]

    def __post_init__(self) -> None:
        object.__setattr__(self, "identifiers", frozenset(self.identifiers))


@dataclass(frozen=True)
class Principal:
    """Trusted identity-provider output, never accepted from operation arguments."""

    actor_id: str
    role: Role
    authorities: frozenset[str]
    grants: tuple[ResourceGrant, ...]

    def __post_init__(self) -> None:
        if not self.actor_id or not isinstance(self.role, Role):
            raise ValueError("A principal requires an actor ID and application role.")
        object.__setattr__(self, "authorities", frozenset(self.authorities))
        object.__setattr__(self, "grants", tuple(self.grants))


@dataclass(frozen=True)
class BackendIdentity:
    username: str
    mode: str  # dedicated_administrator now; native_per_user reserved for another provider
    binding_id: str  # non-secret fingerprint of the server-owned connection configuration


@dataclass(frozen=True)
class OperationScope:
    cluster: str
    kind: str
    identifiers: tuple[str, ...]


@dataclass(frozen=True)
class ApprovalInfo:
    id: str
    requester: str
    approver: str | None
    expires_at: float
    status: str


@dataclass(frozen=True)
class ExecutionContext:
    request_id: str
    principal: Principal
    backend: BackendIdentity
    operation: str
    revision: int
    scope: OperationScope
    approval: ApprovalInfo | None = None


class Classification(str, Enum):
    READ = "read"
    WRITE = "write"


@dataclass(frozen=True)
class OperationPlan:
    """Authorized metadata, never an execution capability or credential."""

    context: ExecutionContext
    classification: Classification
    fingerprint: str
    approval_required: bool


@dataclass(frozen=True)
class InputField:
    """Strict scalar inputs: no coercion, nested native body, or unbounded strings."""

    name: str
    type: type
    max_length: int = 256
    minimum: int = 0
    maximum: int = 1000
    pattern: str | None = None
    choices: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "choices", tuple(self.choices))
        if (
            self.type not in (str, int, bool)
            or type(self.max_length) is not int
            or not 1 <= self.max_length <= 1024
            or type(self.minimum) is not int
            or type(self.maximum) is not int
            or self.minimum > self.maximum
        ):
            raise ValueError("Input fields must have explicit scalar bounds.")
        if self.pattern is not None:
            re.compile(self.pattern)

    def validate(self, value: Any) -> None:
        if type(value) is not self.type:
            raise OperationError("invalid_arguments")
        if self.type is str:
            text = cast(str, value)
            if not 1 <= len(text) <= self.max_length or any(
                ord(c) < 32 or ord(c) == 127 for c in text
            ):
                raise OperationError("invalid_arguments")
            if self.pattern and re.fullmatch(self.pattern, text) is None:
                raise OperationError("invalid_arguments")
            if self.choices and text not in self.choices:
                raise OperationError("invalid_arguments")
        elif self.type is int:
            if not self.minimum <= cast(int, value) <= self.maximum:
                raise OperationError("invalid_arguments")
        elif self.type is not bool:
            raise OperationError("invalid_arguments")


class Backend(Protocol):
    def identity(self, principal: Principal, cluster: str) -> BackendIdentity: ...
    def connect(self, context: ExecutionContext) -> Any: ...


class Authenticator(Protocol):
    def authenticate(self, credential: str) -> Principal: ...


@dataclass(frozen=True)
class PolicyRequest:
    context: ExecutionContext
    phase: str
    classification: Classification
    required_authority: str
    approval_required: bool
    arguments: Mapping[str, Any]

    def to_dict(self) -> dict[str, Any]:
        """JSON-ready input for a future policy adapter; never contains credentials."""
        context = self.context
        return {
            "actor": context.principal.actor_id,
            "role": context.principal.role.value,
            "authorities": sorted(context.principal.authorities),
            "grants": [
                {"cluster": g.cluster, "kind": g.kind, "identifiers": sorted(g.identifiers)}
                for g in context.principal.grants
            ],
            "operation": context.operation,
            "revision": context.revision,
            "phase": self.phase,
            "classification": self.classification.value,
            "required_authority": self.required_authority,
            "scope": {
                "cluster": context.scope.cluster,
                "kind": context.scope.kind,
                "identifiers": list(context.scope.identifiers),
            },
            "backend": {
                "username": context.backend.username,
                "mode": context.backend.mode,
                "binding_id": context.backend.binding_id,
            },
            "approval_required": self.approval_required,
            "approval": None
            if context.approval is None
            else {
                "id": context.approval.id,
                "requester": context.approval.requester,
                "approver": context.approval.approver,
                "expires_at": context.approval.expires_at,
                "status": context.approval.status,
            },
            "arguments": dict(self.arguments),
        }


@dataclass(frozen=True)
class PolicyDecision:
    allow: bool


class Policy(Protocol):
    """Adapters must return a strict decision or raise, including on timeouts.

    An OPA adapter belongs in trusted configuration, with a fixed policy endpoint
    and bounded timeout/response. No user-controlled policy URLs are accepted here.
    """

    def evaluate(self, request: PolicyRequest) -> PolicyDecision: ...


@dataclass(frozen=True)
class Operation:
    name: str
    revision: int
    fields: tuple[InputField, ...]
    classification: Classification
    required_role: Role
    authority: str
    resource_kind: str
    resource_field: str
    approval_required: bool
    execute: Callable[[Any, Mapping[str, Any]], dict[str, Any]] = field(repr=False)
    verify: Callable[[Any, Mapping[str, Any]], bool] | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "fields", tuple(self.fields))
        names = [f.name for f in self.fields]
        if (
            not self.name
            or self.revision < 1
            or not self.authority
            or type(self.classification) is not Classification
            or not isinstance(self.required_role, Role)
            or self.resource_field not in names
            or len(names) != len(set(names))
            or not 1 <= len(names) <= 16
            or type(self.approval_required) is not bool
            or (self.classification is Classification.WRITE and not self.approval_required)
            or any(
                f.type not in (str, int, bool) or not 1 <= f.max_length <= 1024 for f in self.fields
            )
        ):
            raise ValueError("Invalid operation contract; writes require approval.")


@dataclass(frozen=True)
class OperationResult:
    """Only 'verified' reports a confirmed write postcondition."""

    request_id: str
    operation: str
    cluster: str
    status: str  # denied, invalid, preview, completed (read), accepted, verified, unknown, failed
    actor: str | None = None
    application_role: str | None = None
    backend_identity: str | None = None
    scope: OperationScope | None = None
    approval_id: str | None = None
    verification: str = "not_run"
    error_code: str | None = None
    data: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from dataclasses import asdict

        return asdict(self)
