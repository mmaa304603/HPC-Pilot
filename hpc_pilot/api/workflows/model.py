"""Versioned declarative runbooks with strict, bounded rendering (no Jinja/code)."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any, cast

from hpc_pilot.api.operations import InputField, OperationError
from hpc_pilot.rbac import Role


class WorkflowError(OperationError):
    pass


def encode(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value: Any) -> str:
    return hashlib.sha256(encode(value).encode()).hexdigest()


def keys(value: Any, required: set[str], optional: set[str] | None = None) -> None:
    if (
        type(value) is not dict
        or not required <= value.keys()
        or value.keys() - (required | (optional or set()))
    ):
        raise WorkflowError("invalid_workflow")


def name(value: Any) -> str:
    if type(value) is not str or re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,63}", value) is None:
        raise WorkflowError("invalid_workflow_identifier")
    return value


def integer(value: Any, low: int, high: int) -> int:
    if type(value) is not int or not low <= value <= high:
        raise WorkflowError("invalid_workflow_bound")
    return value


def select(value: Any, path: list[str | int]) -> Any:
    for component in path:
        if (
            type(component) is str
            and type(value) is dict
            and component in value
            or type(component) is int
            and type(value) is list
            and 0 <= component < len(value)
        ):
            value = cast(Any, value)[component]
        else:
            raise WorkflowError("condition_path_missing")
    return value


def condition_valid(condition: Any) -> None:
    keys(condition, {"path", "operator", "value"})
    path = condition["path"]
    if (
        type(path) is not list
        or not 1 <= len(path) <= 8
        or any(
            not (type(p) is str and 1 <= len(p) <= 64 or type(p) is int and 0 <= p <= 1000)
            for p in path
        )
    ):
        raise WorkflowError("invalid_condition")
    if condition["operator"] not in ("eq", "contains", "gte", "lte"):
        raise WorkflowError("invalid_condition")
    if type(condition["value"]) not in (str, bool, int) or len(encode(condition["value"])) > 1024:
        raise WorkflowError("invalid_condition")


def matches(data: dict[str, Any], condition: dict[str, Any]) -> bool:
    actual, expected = select(data, condition["path"]), condition["value"]
    operator = condition["operator"]
    if operator == "eq":
        return type(actual) is type(expected) and actual == expected
    if operator == "contains":
        if type(actual) is not list:
            raise WorkflowError("condition_type_mismatch")
        return any(type(item) is type(expected) and item == expected for item in actual)
    if type(actual) not in (int, float) or type(expected) is not int:
        raise WorkflowError("condition_type_mismatch")
    return bool(actual >= expected if operator == "gte" else actual <= expected)


def render(value: Any, inputs: dict[str, Any], variables: dict[str, Any]) -> Any:
    if type(value) is dict:
        if set(value) == {"input"} and type(value["input"]) is str:
            if value["input"] not in inputs:
                raise WorkflowError("unknown_input_reference")
            return inputs[value["input"]]
        if set(value) == {"item"} and type(value["item"]) is str:
            if value["item"] not in variables:
                raise WorkflowError("unknown_item_reference")
            return variables[value["item"]]
        raise WorkflowError("invalid_reference")
    if type(value) in (str, int, bool):
        return value
    if type(value) is list:
        return [render(item, inputs, variables) for item in value]
    raise WorkflowError("invalid_reference")


@dataclass(frozen=True)
class Workflow:
    """Trusted registered document, stored canonically to prevent later mutation."""

    document: str

    @classmethod
    def parse(cls, data: dict[str, Any]) -> Workflow:
        keys(
            data,
            {"schema_version", "name", "revision", "inputs", "steps"},
            {"description", "required_role"},
        )
        if type(data["schema_version"]) is not int or data["schema_version"] != 2:
            raise WorkflowError("legacy_runbook_disabled")
        name(data["name"])
        integer(data["revision"], 1, 1000000)
        Role(data.get("required_role", "admin"))
        if len(encode(data).encode()) > 65536:
            raise WorkflowError("workflow_too_large")
        if type(data["inputs"]) is not list or len(data["inputs"]) > 32:
            raise WorkflowError("invalid_workflow_inputs")
        names = []
        for spec in data["inputs"]:
            keys(
                spec, {"name", "type"}, {"default", "max_length", "minimum", "maximum", "max_items"}
            )
            names.append(name(spec["name"]))
            cls._field(spec)
        if len(names) != len(set(names)):
            raise WorkflowError("duplicate_input")
        return cls(encode(data))

    @staticmethod
    def _field(spec: dict[str, Any]) -> InputField:
        types = {"string": str, "integer": int, "boolean": bool, "string_list": str}
        if spec["type"] not in types:
            raise WorkflowError("invalid_input_type")
        if spec["type"] == "string_list":
            integer(spec.get("max_items", 64), 1, 64)
        return InputField(
            spec["name"],
            types[spec["type"]],
            max_length=spec.get("max_length", 256),
            minimum=spec.get("minimum", 0),
            maximum=spec.get("maximum", 1000),
        )

    @property
    def name(self) -> str:
        return str(json.loads(self.document)["name"])

    @property
    def role(self) -> Role:
        return Role(json.loads(self.document).get("required_role", "admin"))

    def resolve(self, supplied: dict[str, Any]) -> dict[str, Any]:
        specs = json.loads(self.document)["inputs"]
        if type(supplied) is not dict or supplied.keys() - {s["name"] for s in specs}:
            raise WorkflowError("invalid_workflow_inputs")
        result = {}
        for spec in specs:
            if spec["name"] not in supplied and "default" not in spec:
                raise WorkflowError("missing_workflow_input")
            value = supplied.get(spec["name"], spec.get("default"))
            field = self._field(spec)
            if spec["type"] == "string_list":
                if type(value) is not list or not 1 <= len(value) <= spec.get("max_items", 64):
                    raise WorkflowError("invalid_workflow_inputs")
                for item in value:
                    field.validate(item)
            else:
                field.validate(value)
            result[spec["name"]] = value
        if len(encode(result).encode()) > 32768:
            raise WorkflowError("workflow_inputs_too_large")
        return dict(json.loads(encode(result)))

    def expand(self, inputs: dict[str, Any]) -> list[dict[str, Any]]:
        leaves: list[dict[str, Any]] = []

        def visit(steps: Any, prefix: str, variables: dict[str, Any], depth: int) -> None:
            if depth > 4 or type(steps) is not list or not 1 <= len(steps) <= 64:
                raise WorkflowError("invalid_workflow_steps")
            ids = set()
            for step in steps:
                if type(step) is not dict:
                    raise WorkflowError("invalid_workflow_steps")
                ident = name(step.get("id"))
                if ident in ids:
                    raise WorkflowError("duplicate_step")
                ids.add(ident)
                key = prefix + ident
                kind = step.get("kind", "operation")
                if kind == "for_each":
                    keys(step, {"id", "kind", "items", "as", "steps"})
                    variable = name(step["as"])
                    if variable in variables:
                        raise WorkflowError("shadowed_item_variable")
                    items = render(step["items"], inputs, variables)
                    if type(items) is not list or not 1 <= len(items) <= 64:
                        raise WorkflowError("invalid_iteration")
                    for index, item in enumerate(items):
                        visit(
                            step["steps"],
                            f"{key}[{index}].",
                            {**variables, variable: item},
                            depth + 1,
                        )
                    continue
                keys(
                    step,
                    {"id", "operation", "args"},
                    {
                        "kind",
                        "risk_summary",
                        "condition",
                        "timeout_seconds",
                        "interval_seconds",
                        "max_attempts",
                    },
                )
                if kind not in ("operation", "wait_until"):
                    raise WorkflowError("invalid_step_kind")
                if type(step["operation"]) is not str or not 1 <= len(step["operation"]) <= 128:
                    raise WorkflowError("invalid_operation")
                if type(step["args"]) is not dict:
                    raise WorkflowError("invalid_arguments")
                risk = step.get("risk_summary", "")
                if type(risk) is not str or len(risk) > 1024:
                    raise WorkflowError("invalid_risk_summary")
                leaf = {
                    "id": key,
                    "kind": kind,
                    "operation": step["operation"],
                    "arguments": {k: render(v, inputs, variables) for k, v in step["args"].items()},
                    "risk_summary": risk,
                }
                if kind == "wait_until":
                    if "condition" not in step:
                        raise WorkflowError("condition_required")
                    condition_valid(step["condition"])
                    leaf.update(
                        condition=step["condition"],
                        timeout_seconds=integer(step.get("timeout_seconds", 300), 1, 3600),
                        interval_seconds=integer(step.get("interval_seconds", 5), 1, 60),
                        max_attempts=integer(step.get("max_attempts", 60), 1, 100),
                    )
                elif any(
                    k in step
                    for k in ("condition", "timeout_seconds", "interval_seconds", "max_attempts")
                ):
                    raise WorkflowError("invalid_poll_fields")
                leaves.append(leaf)
                if len(leaves) > 256:
                    raise WorkflowError("workflow_expansion_limit")

        visit(json.loads(self.document)["steps"], "", {}, 0)
        return leaves
