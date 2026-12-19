"""Durable runbooks executed exclusively through Batch 2's trusted boundary."""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict
from typing import Any

from hpc_pilot.api.operations import (
    Classification,
    OperationError,
    OperationExecutor,
    OperationPlan,
)
from hpc_pilot.api.workflows.model import Workflow, WorkflowError, digest, matches
from hpc_pilot.api.workflows.store import WorkflowStore

STATES = {
    "planned",
    "running",
    "accepted",
    "verified",
    "failed",
    "interrupted",
    "recovery-required",
}
_bound: ContextVar[tuple[WorkflowRunner, str] | None] = ContextVar("workflow_host", default=None)


def run_bound(
    name: str, inputs: dict[str, Any], *, document: str, **options: Any
) -> dict[str, Any]:
    binding = _bound.get()
    if binding is None:
        raise WorkflowError("authentication_required")
    runner, credential = binding
    registered = runner._catalog.get(name)
    if registered is None or registered.document != document:
        raise WorkflowError("workflow_registration_mismatch")
    return runner.run(name, inputs, credential=credential, **options)


class WorkflowRunner:
    def __init__(
        self,
        executor: OperationExecutor,
        store: WorkflowStore,
        workflows: Iterable[Workflow],
        *,
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.executor, self.store = executor, store
        self.clock, self.sleep = clock, sleep
        self._catalog: dict[str, Workflow] = {}
        for workflow in workflows:
            if workflow.name in self._catalog:
                raise ValueError("Duplicate workflow")
            self._catalog[workflow.name] = workflow

    @contextmanager
    def bind(self, credential: str) -> Iterator[None]:
        """Trusted host only; no credentials or identity fields enter tool arguments."""
        self.executor.authenticate(credential)
        token = _bound.set((self, credential))
        try:
            yield
        finally:
            _bound.reset(token)

    def _plan(
        self,
        name: str,
        inputs: dict[str, Any],
        credential: str,
        cluster: str,
    ) -> tuple[Workflow, dict[str, Any], list[dict[str, Any]], list[OperationPlan]]:
        actor = self.executor.authenticate(credential)
        workflow = self._catalog.get(name)
        if workflow is None:
            raise WorkflowError("workflow_not_registered")
        if actor.role < workflow.role:
            raise WorkflowError("authority_denied")
        resolved = workflow.resolve(inputs)
        steps = workflow.expand(resolved)
        plans = []
        for step in steps:
            plan = self.executor.plan(credential, step["operation"], cluster, step["arguments"])
            if plan.context.principal != actor:
                raise WorkflowError("authentication_changed")
            if step["kind"] == "wait_until" and plan.classification is not Classification.READ:
                raise WorkflowError("poll_requires_read_operation")
            step.update(
                binding=plan.fingerprint,
                classification=plan.classification.value,
                scope=json.loads(json.dumps(asdict(plan.context.scope))),
                backend=asdict(plan.context.backend),
                revision=plan.context.revision,
                approval_required=plan.approval_required,
            )
            plans.append(plan)
        return workflow, resolved, steps, plans

    @staticmethod
    def _identity(workflow: Workflow, inputs: dict[str, Any], steps: list[dict[str, Any]]) -> str:
        return digest({"workflow": workflow.document, "inputs": inputs, "steps": steps})

    def _validate(
        self,
        record: dict[str, Any],
        workflow: Workflow,
        inputs: dict[str, Any],
        steps: list[dict[str, Any]],
        actor: str,
        cluster: str,
        mode: str,
    ) -> None:
        if (
            record.get("schema_version") != 1
            or record.get("workflow") != workflow.name
            or record.get("identity") != self._identity(workflow, inputs, steps)
            or record.get("actor") != actor
            or record.get("cluster") != cluster
            or record.get("inputs") != inputs
            or record.get("mode") != mode
            or record.get("status") not in STATES
        ):
            raise WorkflowError("resume_identity_mismatch")
        actions = record.get("actions")
        if type(actions) is not list or len(actions) != len(steps):
            raise WorkflowError("workflow_state_corrupt")
        incomplete = False
        for action, step in zip(actions, steps, strict=True):
            if (
                type(action) is not dict
                or action.get("spec") != step
                or action.get("state") not in STATES
                or type(action.get("attempts")) is not int
                or not 0 <= action["attempts"] <= 100
            ):
                raise WorkflowError("workflow_state_corrupt")
            if mode == "apply":
                if action["state"] == "verified" and incomplete:
                    raise WorkflowError("workflow_state_corrupt")
                incomplete |= action["state"] != "verified"
            result = action.get("result")
            for prior in (result, action.get("execution_result")):
                if prior is None:
                    continue
                if type(prior) is not dict or prior.get("status") not in (
                    "preview",
                    "completed",
                    "accepted",
                    "verified",
                    "unknown",
                    "failed",
                    "denied",
                    "invalid",
                ):
                    raise WorkflowError("prior_result_invalid")
                if prior["status"] in ("completed", "accepted", "verified", "unknown") and (
                    prior.get("actor") != actor
                    or prior.get("cluster") != cluster
                    or prior.get("operation") != step["operation"]
                    or prior.get("scope") != step["scope"]
                    or prior.get("backend_identity") != step["backend"]["username"]
                ):
                    raise WorkflowError("prior_result_invalid")
            execution = action.get("execution_result")
            if (
                step["classification"] == "write"
                and action["state"] in ("planned", "failed")
                and execution is not None
                and execution["status"] in ("unknown", "accepted", "verified")
            ):
                raise WorkflowError("prior_result_invalid")
            if action["state"] == "verified":
                expected = "verified" if step["classification"] == "write" else "completed"
                if (
                    type(result) is not dict
                    or result.get("status") != expected
                    or result.get("actor") != actor
                    or result.get("cluster") != cluster
                    or result.get("operation") != step["operation"]
                    or result.get("scope") != json.loads(json.dumps(step["scope"]))
                    or result.get("backend_identity") != step["backend"]["username"]
                    or (
                        step["kind"] == "wait_until"
                        and not matches(result["data"], step["condition"])
                    )
                ):
                    raise WorkflowError("prior_result_invalid")
        if record["status"] == "verified" and incomplete:
            raise WorkflowError("workflow_state_corrupt")

    def run(
        self,
        name: str,
        inputs: dict[str, Any],
        *,
        credential: str,
        cluster: str = "default",
        mode: str = "preview",
        resume_run_id: str | None = None,
        interrupted: Callable[[], bool] = lambda: False,
    ) -> dict[str, Any]:
        if mode not in ("preview", "apply"):
            raise WorkflowError("invalid_workflow_mode")
        workflow, resolved, steps, plans = self._plan(name, inputs, credential, cluster)
        actor = plans[0].context.principal.actor_id
        run_id = resume_run_id if resume_run_id is not None else uuid.uuid4().hex
        with self.store.claim(run_id):
            if resume_run_id is not None:
                record = self.store.load(run_id)
                self._validate(record, workflow, resolved, steps, actor, cluster, mode)
            else:
                record = {
                    "schema_version": 1,
                    "run_id": run_id,
                    "workflow": name,
                    "identity": self._identity(workflow, resolved, steps),
                    "actor": actor,
                    "cluster": cluster,
                    "mode": mode,
                    "inputs": resolved,
                    "started_at": self.clock(),
                    "status": "planned",
                    "error": None,
                    "actions": [
                        {
                            "spec": step,
                            "state": "planned",
                            "result": None,
                            "execution_result": None,
                            "approval_id": None,
                            "approval": None,
                            "attempts": 0,
                            "deadline": None,
                            "last_poll_at": None,
                            "error": None,
                        }
                        for step in steps
                    ],
                }
                self.store.create(record)
            if mode == "preview":
                return self._preview(record, credential)
            if record["status"] == "verified":
                return record
            resources = [
                (cluster, p.context.scope.kind, resource)
                for p in plans
                for resource in p.context.scope.identifiers
            ]
            try:
                self.store.reserve(run_id, resources)
            except WorkflowError as exc:
                record.update(status="interrupted", error=exc.code)
                self.store.save(record)
                return record
            record.update(status="running", error=None)
            self.store.save(record)
            try:
                for action in record["actions"]:
                    if action["state"] == "verified":
                        continue
                    if interrupted():
                        raise KeyboardInterrupt
                    if not self._action(record, action, credential, interrupted):
                        return record
                record.update(status="verified", error=None)
                self.store.save(record, release=True)
            except KeyboardInterrupt:
                for action in record["actions"]:
                    if action["state"] == "running":
                        action["state"] = (
                            "recovery-required"
                            if action["spec"]["classification"] == "write"
                            else "interrupted"
                        )
                record.update(status="interrupted", error="interrupted")
                self.store.save(record)
            except OperationError as exc:
                # A denied leaf stops the enclosing workflow, including nested iterations.
                active = next((a for a in record["actions"] if a["state"] != "verified"), None)
                if active is None:
                    raise
                state = (
                    "recovery-required"
                    if (
                        active["spec"]["classification"] == "write"
                        and active["state"] in ("running", "accepted", "recovery-required")
                    )
                    else "failed"
                )
                self._stop(record, active, state, exc.code)
            return record

    def _preview(self, record: dict[str, Any], credential: str) -> dict[str, Any]:
        for action in record["actions"]:
            action.update(state="planned", error=None)
            spec = action["spec"]
            result = self.executor.execute(
                credential,
                spec["operation"],
                record["cluster"],
                spec["arguments"],
                mode="preview",
            )
            action["result"] = result.to_dict()
            if result.status != "preview":
                return self._stop(record, action, "failed", result.error_code or "preview_failed")
        record.update(status="planned", error=None)
        self.store.save(record)
        return record

    def _stop(
        self,
        record: dict[str, Any],
        action: dict[str, Any],
        state: str,
        error: str | None,
    ) -> dict[str, Any]:
        action.update(state=state, error=error)
        record.update(status=state, error=error)
        self.store.save(record)
        return record

    def _action(
        self,
        record: dict[str, Any],
        action: dict[str, Any],
        credential: str,
        interrupted: Callable[[], bool],
    ) -> bool:
        spec = action["spec"]
        # Recheck current authority/configuration immediately before every leaf.
        plan = self.executor.plan(
            credential, spec["operation"], record["cluster"], spec["arguments"]
        )
        if plan.fingerprint != spec["binding"]:
            self._stop(record, action, "failed", "execution_identity_changed")
            return False
        if spec["classification"] == "write" and action["state"] in (
            "running",
            "accepted",
            "recovery-required",
            "interrupted",
        ):
            result = self.executor.reconcile(
                credential,
                spec["operation"],
                record["cluster"],
                spec["arguments"],
            )
            action["result"] = result.to_dict()
            if result.status == "verified":
                action.update(state="verified", error=None)
                self.store.save(record)
                return True
            self._stop(
                record, action, "recovery-required", result.error_code or "effect_unresolved"
            )
            return False
        if spec["approval_required"]:
            if action["state"] == "failed":
                # Only known failed/denied executions reach here; uncertainty is handled above.
                action["approval_id"] = None
            if action["approval_id"] is None:
                approval = self.executor.request_approval(
                    credential,
                    spec["operation"],
                    record["cluster"],
                    spec["arguments"],
                    request_binding=f"workflow:{record['run_id']}:{spec['id']}",
                )
                action.update(approval_id=approval.id, approval=asdict(approval), state="planned")
                record.update(status="interrupted", error="approval_required")
                self.store.save(record)
                return False
        if spec["kind"] == "wait_until":
            return self._poll(record, action, credential, interrupted)
        action.update(state="running", error=None)
        self.store.save(record)  # Durable intent precedes any native side effect.
        result = self.executor.execute(
            credential,
            spec["operation"],
            record["cluster"],
            spec["arguments"],
            mode="execute",
            approval_id=action["approval_id"],
            approval_binding=f"workflow:{record['run_id']}:{spec['id']}"
            if spec["approval_required"]
            else None,
        )
        action["result"] = action["execution_result"] = result.to_dict()
        if result.status in ("completed", "verified"):
            action.update(state="verified", error=None)
            self.store.save(record)
            return True
        state = {"accepted": "accepted", "unknown": "recovery-required"}.get(
            result.status, "failed"
        )
        self._stop(record, action, state, result.error_code)
        return False

    def _poll(
        self,
        record: dict[str, Any],
        action: dict[str, Any],
        credential: str,
        interrupted: Callable[[], bool],
    ) -> bool:
        spec = action["spec"]
        if action["deadline"] is None:
            action["deadline"] = self.clock() + spec["timeout_seconds"]
        while True:
            if interrupted():
                raise KeyboardInterrupt
            now = self.clock()
            error = None
            if action["last_poll_at"] is not None and now < action["last_poll_at"]:
                error = "clock_moved_backwards"
            elif now >= action["deadline"]:
                error = "poll_timeout"
            elif action["attempts"] >= spec["max_attempts"]:
                error = "poll_attempts_exhausted"
            if error:
                self._stop(record, action, "failed", error)
                return False
            action.update(state="running", attempts=action["attempts"] + 1, last_poll_at=now)
            self.store.save(record)
            result = self.executor.execute(
                credential,
                spec["operation"],
                record["cluster"],
                spec["arguments"],
                mode="execute",
            )
            action["result"] = result.to_dict()
            self.store.save(record)
            if result.status != "completed":
                self._stop(record, action, "failed", result.error_code or "poll_failed")
                return False
            try:
                satisfied = matches(result.data, spec["condition"])
            except WorkflowError as exc:
                self._stop(record, action, "failed", exc.code)
                return False
            if self.clock() >= action["deadline"]:
                self._stop(record, action, "failed", "poll_timeout")
                return False
            if satisfied:
                action.update(state="verified", error=None)
                self.store.save(record)
                return True
            if action["attempts"] >= spec["max_attempts"]:
                self._stop(record, action, "failed", "poll_attempts_exhausted")
                return False
            self.sleep(max(0, min(spec["interval_seconds"], action["deadline"] - self.clock())))

    def approve(self, run_id: str, step_id: str, *, credential: str) -> dict[str, Any]:
        """Trusted reviewer session; the runner never approves on the requester's behalf."""
        self.executor.authenticate(credential)
        with self.store.claim(run_id):
            record = self.store.load(run_id)
            workflow = self._catalog.get(record["workflow"])
            if workflow is None:
                raise WorkflowError("workflow_not_registered")
            steps = [a["spec"] for a in record["actions"]]
            if record["identity"] != self._identity(workflow, record["inputs"], steps):
                raise WorkflowError("resume_identity_mismatch")
            action = next((a for a in record["actions"] if a["spec"]["id"] == step_id), None)
            if (
                record["mode"] != "apply"
                or action is None
                or action["state"] != "planned"
                or action["approval_id"] is None
            ):
                raise WorkflowError("approval_invalid")
            info = self.executor.approve(credential, action["approval_id"])
            action["approval"] = asdict(info)
            self.store.save(record)
            return asdict(info)
