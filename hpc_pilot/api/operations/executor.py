"""Fail-closed operational boundary. Only trusted host code constructs this runtime."""

from __future__ import annotations

import hashlib
import json
import threading
import time
import uuid
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import Any, cast

from hpc_pilot.api.operations.contracts import (
    ApprovalInfo,
    Authenticator,
    Backend,
    Classification,
    ExecutionContext,
    Operation,
    OperationError,
    OperationPlan,
    OperationResult,
    OperationScope,
    Policy,
    PolicyDecision,
    PolicyRequest,
    Principal,
)
from hpc_pilot.api.slurm import SlurmAPIError

_active_hook: ContextVar[tuple[str, Any, Any, str] | None] = ContextVar("slurm_hook", default=None)
_bound: ContextVar[tuple[OperationExecutor, str] | None] = ContextVar(
    "slurm_executor", default=None
)
_authorized: ContextVar[tuple[Any, ExecutionContext, Any] | None] = ContextVar(
    "slurm_authorized", default=None
)


def require_backend_context(context: ExecutionContext) -> None:
    active = _authorized.get()
    if active is None or active[1] is not context:
        raise OperationError("direct_execution_forbidden")


def require_hook(operation: str, client: Any, arguments: Mapping[str, Any], phase: str) -> None:
    """Reject direct invocation of built-in hooks outside the authorized executor."""
    active = _active_hook.get()
    if (
        active is None
        or active[0] != operation
        or active[1] is not client
        or active[2] is not arguments
        or active[3] != phase
    ):
        raise OperationError("direct_execution_forbidden")


def execute_bound(
    operation: str,
    cluster: str,
    arguments: dict[str, Any],
    *,
    preview: bool = True,
    approval_id: str | None = None,
) -> dict[str, Any]:
    """Tool bridge: actor, role and credentials cannot be supplied by tool arguments."""
    binding = _bound.get()
    if binding is None:
        raise OperationError("authentication_required")
    if type(preview) is not bool:
        raise OperationError("invalid_arguments")
    executor, credential = binding
    return executor.execute(
        credential,
        operation,
        cluster,
        arguments,
        mode="preview" if preview else "execute",
        approval_id=approval_id,
    ).to_dict()


@dataclass(frozen=True)
class _Approval:
    info: ApprovalInfo
    fingerprint: str
    operation: str
    cluster: str
    arguments: Mapping[str, Any]
    backend_binding: str
    request_binding: str | None = None


def _audit_result(result: OperationResult) -> None:
    from hpc_pilot.audit import AuditEvent, log_audit

    log_audit(
        AuditEvent(
            tool=result.operation,
            actor=result.actor or "unauthenticated",
            role=result.application_role or "unauthenticated",
            args={
                "request_id": result.request_id,
                "cluster": result.cluster,
                "backend_identity": result.backend_identity,
                "status": result.status,
                "approval_id": result.approval_id,
            },
            dry_run=result.status == "preview",
            ts=time.time(),
            returncode=0
            if result.status in ("preview", "completed", "accepted", "verified")
            else 1,
            error=result.error_code or "",
        )
    )


class OperationExecutor:
    """One immutable operation catalog, trusted providers and single-use approvals.

    Python code with access to credentials/provider construction is trusted.
    This is a boundary for requests and tool calls, not a Python sandbox.
    """

    def __init__(
        self,
        operations: Iterable[Operation],
        *,
        authenticator: Authenticator,
        backend: Backend,
        policy: Policy | None = None,
        clock: Callable[[], float] = time.time,
        audit: Callable[[OperationResult], None] = _audit_result,
    ) -> None:
        catalog = {}
        for operation in operations:
            if type(operation) is not Operation or operation.name in catalog:
                raise ValueError("Operations must be unique trusted definitions.")
            catalog[operation.name] = operation
        self._catalog = MappingProxyType(catalog)
        self._authenticator = authenticator
        self._backend = backend
        self._policy = policy
        self._clock = clock
        self._audit = audit
        self._approvals: dict[str, _Approval] = {}
        self._approval_lock = threading.Lock()

    def describe(self) -> list[dict[str, Any]]:
        """Public metadata contains no execution hooks, identity records or secrets."""
        return [
            {
                "name": op.name,
                "revision": op.revision,
                "classification": op.classification.value,
                "required_role": op.required_role.value,
                "authority": op.authority,
                "approval_required": op.approval_required,
                "verification": op.verify is not None,
                "inputs": [
                    {
                        "name": f.name,
                        "type": f.type.__name__,
                        "max_length": f.max_length,
                        "minimum": f.minimum,
                        "maximum": f.maximum,
                        "pattern": f.pattern,
                        "choices": list(f.choices),
                    }
                    for f in op.fields
                ],
            }
            for op in self._catalog.values()
        ]

    def _authenticate(self, credential: str) -> Principal:
        try:
            principal = self._authenticator.authenticate(credential)
            if type(principal) is not Principal:
                raise ValueError("Invalid principal")
            return principal
        except Exception:
            raise OperationError("authentication_failed") from None

    def authenticate(self, credential: str) -> Principal:
        """Authenticate host sessions without accepting caller-supplied identity fields."""
        return self._authenticate(credential)

    def plan(
        self, credential: str, operation: str, cluster: str, arguments: dict[str, Any]
    ) -> OperationPlan:
        """Validate and authorize without native I/O; execution always checks again."""
        op, context, values = self._prepare(
            credential, operation, cluster, arguments, uuid.uuid4().hex
        )
        self._evaluate(op, context, values, "preview")
        if self._authenticate(credential) != context.principal:
            raise OperationError("authentication_changed")
        return OperationPlan(
            context,
            op.classification,
            self._fingerprint(op, context, values),
            op.approval_required,
        )

    def reconcile(
        self, credential: str, operation: str, cluster: str, arguments: dict[str, Any]
    ) -> OperationResult:
        """Authorized verification only. Never dispatch or retry a mutation.

        A false postcondition is not proof that an uncertain mutation had no effect.
        Only a verified result permits a workflow to advance automatically.
        """
        result = OperationResult(uuid.uuid4().hex, "invalid", "unresolved", "denied")
        try:
            op, context, values = self._prepare(
                credential, operation, cluster, arguments, result.request_id
            )
            self._evaluate(op, context, values, "verify")
            if self._authenticate(credential) != context.principal:
                raise OperationError("authentication_changed")
            result = replace(
                result,
                operation=op.name,
                cluster=cluster,
                actor=context.principal.actor_id,
                application_role=context.principal.role.value,
                backend_identity=context.backend.username,
                scope=context.scope,
            )
            if op.classification is not Classification.WRITE or op.verify is None:
                raise OperationError("verification_unavailable")
            token = _authorized.set((self, context, values))
            try:
                client = self._backend.connect(context)
                if client.username != context.backend.username:
                    raise OperationError("backend_identity_mismatch")
                verified = self._hook(op, client, values, "verify")
                if type(verified) is not bool:
                    raise OperationError("invalid_verification")
                result = replace(
                    result,
                    status="verified" if verified else "accepted",
                    verification="verified" if verified else "pending",
                    data={"postcondition_observed": verified},
                )
            finally:
                _authorized.reset(token)
        except OperationError as exc:
            result = replace(result, error_code=exc.code)
        except Exception:
            result = replace(result, status="failed", error_code="verification_failed")
        try:
            self._audit(result)
        except Exception:
            result = replace(result, error_code="audit_failed")
        return result

    @contextmanager
    def bind(self, credential: str) -> Iterator[None]:
        """Trusted host binding; never register this method as an agent tool.

        Authentication is repeated at each execution, so expiry/revocation applies
        even to an already-bound host context. The binding is reset on exit.
        """
        self._authenticate(credential)
        token = _bound.set((self, credential))
        try:
            yield
        finally:
            _bound.reset(token)

    def _prepare(
        self,
        credential: str,
        operation: str,
        cluster: str,
        arguments: dict[str, Any],
        request_id: str,
        approval: ApprovalInfo | None = None,
    ) -> tuple[Operation, ExecutionContext, Mapping[str, Any]]:
        principal = self._authenticate(credential)
        if type(operation) is not str or len(operation) > 128 or operation not in self._catalog:
            raise OperationError("unsupported_operation")
        op = self._catalog[operation]
        if type(cluster) is not str or not 1 <= len(cluster) <= 128:
            raise OperationError("invalid_arguments")
        if type(arguments) is not dict or set(arguments) != {f.name for f in op.fields}:
            raise OperationError("invalid_arguments")
        values = dict(arguments)
        for field in op.fields:
            field.validate(values[field.name])
        if len(json.dumps(values).encode()) > 4096:
            raise OperationError("invalid_arguments")
        resource = values[op.resource_field]
        if principal.role < op.required_role or op.authority not in principal.authorities:
            raise OperationError("authority_denied")
        if not any(
            g.cluster == cluster and g.kind == op.resource_kind and resource in g.identifiers
            for g in principal.grants
        ):
            raise OperationError("scope_denied")
        try:
            backend_identity = self._backend.identity(principal, cluster)
        except Exception:
            raise OperationError("backend_identity_unavailable") from None
        context = ExecutionContext(
            request_id,
            principal,
            backend_identity,
            op.name,
            op.revision,
            OperationScope(cluster, op.resource_kind, (resource,)),
            approval,
        )
        return op, context, MappingProxyType(values)

    def _evaluate(
        self, op: Operation, context: ExecutionContext, arguments: Mapping[str, Any], phase: str
    ) -> None:
        if self._policy is None:
            raise OperationError("policy_unavailable")
        try:
            decision = self._policy.evaluate(
                PolicyRequest(
                    context, phase, op.classification, op.authority, op.approval_required, arguments
                )
            )
        except Exception:
            raise OperationError("policy_failed") from None
        if type(decision) is not PolicyDecision or type(decision.allow) is not bool:
            raise OperationError("policy_failed")
        if decision.allow is not True:
            raise OperationError("policy_denied")

    @staticmethod
    def _fingerprint(op: Operation, context: ExecutionContext, arguments: Mapping[str, Any]) -> str:
        value = PolicyRequest(
            context, "execute", op.classification, op.authority, op.approval_required, arguments
        ).to_dict()
        value.pop("approval")
        return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()

    def request_approval(
        self,
        credential: str,
        operation: str,
        cluster: str,
        arguments: dict[str, Any],
        *,
        request_binding: str | None = None,
    ) -> ApprovalInfo:
        op, context, values = self._prepare(
            credential, operation, cluster, arguments, uuid.uuid4().hex
        )
        if not op.approval_required:
            raise OperationError("approval_not_required")
        if request_binding is not None and (
            type(request_binding) is not str or not 1 <= len(request_binding) <= 512
        ):
            raise OperationError("invalid_approval_binding")
        self._evaluate(op, context, values, "request_approval")
        info = ApprovalInfo(
            uuid.uuid4().hex, context.principal.actor_id, None, self._clock() + 300, "pending"
        )
        record = _Approval(
            info,
            self._fingerprint(op, context, values),
            operation,
            cluster,
            values,
            context.backend.binding_id,
            request_binding,
        )
        with self._approval_lock:
            self._approvals = {
                k: v for k, v in self._approvals.items() if v.info.expires_at > self._clock()
            }
            if len(self._approvals) >= 1024:
                raise OperationError("approval_capacity")
            self._approvals[info.id] = record
        return info

    def _get_approval(self, approval_id: str | None) -> _Approval:
        if type(approval_id) is not str or len(approval_id) != 32:
            raise OperationError("approval_required")
        record = self._approvals.get(approval_id)
        if record is None or record.info.expires_at <= self._clock():
            raise OperationError("approval_invalid")
        return record

    def approve(self, credential: str, approval_id: str) -> ApprovalInfo:
        # Authenticate before looking up anything about another request.
        self._authenticate(credential)
        with self._approval_lock:
            record = self._get_approval(approval_id)
        op, context, values = self._prepare(
            credential,
            record.operation,
            record.cluster,
            dict(record.arguments),
            uuid.uuid4().hex,
            record.info,
        )
        if (
            context.principal.actor_id == record.info.requester
            or "slurm.approve" not in context.principal.authorities
            or context.backend.binding_id != record.backend_binding
        ):
            raise OperationError("approval_authority_denied")
        self._evaluate(op, context, values, "approve")
        if self._authenticate(credential) != context.principal:
            raise OperationError("authentication_changed")
        # Check again under lock after policy evaluation, without holding a lock
        # around an external policy provider.
        with self._approval_lock:
            current = self._get_approval(approval_id)
            if current is not record or current.info.status != "pending":
                raise OperationError("approval_invalid")
            info = replace(record.info, approver=context.principal.actor_id, status="approved")
            self._approvals[approval_id] = replace(record, info=info)
        return info

    def _consume(
        self, op: Operation, context: ExecutionContext, arguments: Mapping[str, Any]
    ) -> None:
        with self._approval_lock:
            record = self._get_approval(context.approval.id if context.approval else None)
            if record.info.status != "approved" or record.fingerprint != self._fingerprint(
                op, context, arguments
            ):
                raise OperationError("approval_invalid")
            self._approvals[record.info.id] = replace(
                record, info=replace(record.info, status="consumed")
            )

    @staticmethod
    def _hook(op: Operation, client: Any, values: Mapping[str, Any], phase: str) -> Any:
        active = _authorized.get()
        if active is None or active[1].operation != op.name or active[2] is not values:
            raise OperationError("direct_execution_forbidden")
        token = _active_hook.set((op.name, client, values, phase))
        try:
            if phase == "execute":
                return op.execute(client, values)
            if op.verify is None:
                raise OperationError("verification_unavailable")
            return op.verify(client, values)
        finally:
            _active_hook.reset(token)

    @staticmethod
    def _data(data: Any, client: Any) -> dict[str, Any]:
        if type(data) is not dict:
            raise OperationError("invalid_result")
        encoded = json.dumps(data, allow_nan=False)
        if len(encoded.encode()) > 32768:
            raise OperationError("result_too_large")
        secret = getattr(client, "token", "")
        if isinstance(secret, str) and secret:
            encoded = encoded.replace(secret, "[redacted]")
        return cast(dict[str, Any], json.loads(encoded))

    def execute(
        self,
        credential: str,
        operation: str,
        cluster: str,
        arguments: dict[str, Any],
        *,
        mode: str = "preview",
        approval_id: str | None = None,
        approval_binding: str | None = None,
    ) -> OperationResult:
        # Do not echo arbitrary unvalidated argument values or credentials in errors.
        result = OperationResult(
            uuid.uuid4().hex,
            operation if type(operation) is str and operation in self._catalog else "invalid",
            "unresolved",
            "denied",
        )
        try:
            if mode not in ("preview", "execute"):
                raise OperationError("invalid_arguments")
            op, context, values = self._prepare(
                credential, operation, cluster, arguments, result.request_id
            )
            result = replace(
                result,
                actor=context.principal.actor_id,
                application_role=context.principal.role.value,
                backend_identity=context.backend.username,
                scope=context.scope,
                cluster=context.scope.cluster,
            )
            if approval_id is not None or (mode == "execute" and op.approval_required):
                with self._approval_lock:
                    record = self._get_approval(approval_id)
                    if (
                        record.fingerprint != self._fingerprint(op, context, values)
                        or record.request_binding != approval_binding
                    ):
                        raise OperationError("approval_invalid")
                context = replace(context, approval=record.info)
                result = replace(result, approval_id=record.info.id)
            self._evaluate(op, context, values, mode)
            # Policy evaluation may take time. Recheck expiry/revocation before dispatch.
            if self._authenticate(credential) != context.principal:
                raise OperationError("authentication_changed")
            if mode == "preview":
                result = replace(
                    result,
                    status="preview",
                    data={
                        "arguments": dict(values),
                        "approval_required": op.approval_required,
                        "backend_contacted": False,
                    },
                )
            else:
                if op.approval_required:
                    self._consume(op, context, values)
                    if context.approval is None:
                        raise OperationError("approval_required")
                    context = replace(
                        context, approval=replace(context.approval, status="consumed")
                    )
                token = _authorized.set((self, context, values))
                try:
                    result = self._execute(op, context, values, credential, result)
                finally:
                    _authorized.reset(token)
        except OperationError as exc:
            result = replace(
                result,
                status="invalid" if exc.code == "invalid_arguments" else "denied",
                error_code=exc.code,
            )
        except Exception:
            result = replace(result, status="denied", error_code="execution_precondition_failed")
        try:
            self._audit(result)
        except Exception:
            # Preserve the actual operational outcome if recording it fails.
            result = replace(result, error_code="audit_failed")
        return result

    def _execute(
        self,
        op: Operation,
        context: ExecutionContext,
        values: Mapping[str, Any],
        credential: str,
        result: OperationResult,
    ) -> OperationResult:
        active = _authorized.get()
        if (
            active is None
            or active[0] is not self
            or active[1] is not context
            or active[2] is not values
        ):
            raise OperationError("direct_execution_forbidden")
        try:
            client = self._backend.connect(context)
            if client.username != context.backend.username:
                raise OperationError("backend_identity_mismatch")
        except Exception:
            return replace(result, status="failed", error_code="backend_identity_unavailable")
        try:
            data = self._data(self._hook(op, client, values, "execute"), client)
        except SlurmAPIError as exc:
            return replace(
                result, status="unknown" if exc.outcome_unknown else "failed", error_code=exc.code
            )
        except Exception:
            return replace(
                result,
                status="unknown" if op.classification is Classification.WRITE else "failed",
                error_code="backend_execution_failed",
            )
        if op.classification is Classification.READ:
            return replace(result, status="completed", data=data)
        result = replace(result, status="accepted", data=data)
        if op.verify is None:
            return result
        try:
            if self._authenticate(credential) != context.principal:
                raise OperationError("authentication_changed")
            self._evaluate(op, context, values, "verify")
            verified = self._hook(op, client, values, "verify")
            if type(verified) is not bool:
                raise OperationError("invalid_verification")
            return replace(
                result,
                status="verified" if verified else "accepted",
                verification="verified" if verified else "pending",
            )
        except Exception:
            return replace(result, verification="failed", error_code="verification_failed")
