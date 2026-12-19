"""Runbook discovery and compatibility bridge to the trusted API workflow runner.

Legacy CLI runbooks remain discoverable but disabled. Version 2 execution needs
an explicitly registered Workflow and a trusted WorkflowRunner.bind() session.
Old JSON run records and caller-supplied actor/role fields are not authorization.
"""

from __future__ import annotations

import os
from dataclasses import asdict, dataclass, field
from typing import Any

from hpc_pilot.api.workflows import Workflow
from hpc_pilot.api.workflows.model import name as validate_name
from hpc_pilot.api.workflows.runner import run_bound
from hpc_pilot.paths import skills_dir


@dataclass
class SkillInput:
    name: str
    type: str = "string"
    required: bool = False
    default: Any = None


@dataclass
class SkillStep:
    id: str
    tool: str = ""
    builtin: str = ""
    args: dict[str, Any] = field(default_factory=dict)
    approval: str = ""
    risk_summary: str = ""


@dataclass
class Skill:
    """Legacy metadata only; execution requires explicit version 2 migration."""

    name: str
    description: str = ""
    required_role: str = "operator"
    inputs: list[SkillInput] = field(default_factory=list)
    steps: list[SkillStep] = field(default_factory=list)
    on_failure: str = "abort"


def _parse_skill(data: dict[str, Any]) -> Skill | Workflow:
    if data.get("schema_version") == 2:
        return Workflow.parse(data)
    return Skill(
        name=str(data.get("name", "")),
        description=str(data.get("description", "")),
        required_role=str(data.get("required_role", "operator")),
        inputs=[
            SkillInput(
                name=str(i["name"]),
                type=str(i.get("type", "string")),
                required=bool(i.get("required", False)),
                default=i.get("default"),
            )
            for i in data.get("inputs", [])
        ],
        steps=[
            SkillStep(
                id=str(s.get("id", f"step_{index}")),
                tool=str(s.get("tool", "")),
                builtin=str(s.get("builtin", "")),
                args=dict(s.get("args") or {}),
                approval=str(s.get("approval", "")),
                risk_summary=str(s.get("risk_summary", "")),
            )
            for index, s in enumerate(data.get("steps", []))
        ],
        on_failure=str(data.get("on_failure", "abort")),
    )


_BUILTIN_DIR = os.path.join(os.path.dirname(__file__), "builtin")


def _skill_dirs() -> list[str]:
    return [path for path in (_BUILTIN_DIR, skills_dir()) if os.path.isdir(path)]


def load_skill(name: str) -> Skill | Workflow:
    import yaml

    validate_name(name)
    for directory in _skill_dirs():
        path = os.path.join(directory, f"{name}.yaml")
        if os.path.isfile(path):
            with open(path) as source:
                content = source.read(65537)
            if len(content.encode()) > 65536:
                raise ValueError("Runbook too large")
            return _parse_skill(yaml.safe_load(content))
    raise FileNotFoundError(f"Skill not found: {name!r}")


def list_skills() -> list[dict[str, str]]:
    import yaml

    seen: set[str] = set()
    result = []
    for directory in _skill_dirs():
        for filename in sorted(os.listdir(directory)):
            if not filename.endswith(".yaml") or filename[:-5] in seen:
                continue
            seen.add(filename[:-5])
            try:
                with open(os.path.join(directory, filename)) as source:
                    data = yaml.safe_load(source.read(65537)) or {}
                result.append(
                    {
                        "name": str(data.get("name", filename[:-5])),
                        "description": str(data.get("description", "")),
                        "required_role": str(data.get("required_role", "operator")),
                        "execution": "requires_trusted_registration"
                        if data.get("schema_version") == 2
                        else "migration_required",
                    }
                )
            except (OSError, ValueError, TypeError, AttributeError, yaml.YAMLError):
                continue
    return result


class SkillRunner:
    """Compatibility facade. The host supplies authentication through a binding."""

    def __init__(self, cluster: str = "default") -> None:
        self.cluster = cluster

    def run(
        self,
        name: str,
        inputs: dict[str, Any],
        *,
        role: Any = None,
        actor: str | None = None,
        mode: str = "preview",
        resume_run_id: str | None = None,
    ) -> dict[str, Any]:
        skill = load_skill(name)
        if not isinstance(skill, Workflow):
            raise ValueError(
                "Legacy runbooks are paused during the API prototype migration; "
                "explicitly migrate and register a version 2 trusted workflow."
            )
        # role/actor are accepted only for source compatibility, never used as authority.
        return run_bound(
            name,
            inputs,
            document=skill.document,
            cluster=self.cluster,
            mode=mode,
            resume_run_id=resume_run_id,
        )


def hpc_skill_describe(name: str) -> str:
    import json

    import yaml

    skill = load_skill(name)
    data = json.loads(skill.document) if isinstance(skill, Workflow) else asdict(skill)
    return str(yaml.safe_dump(data, sort_keys=False))


def hpc_skill_run(
    name: str,
    inputs: dict[str, Any] | None = None,
    *,
    role: Any = None,
    actor: str | None = None,
    cluster: str = "default",
    mode: str = "preview",
    resume_run_id: str | None = None,
) -> dict[str, Any]:
    return SkillRunner(cluster).run(
        name,
        inputs if inputs is not None else {},
        role=role,
        actor=actor,
        mode=mode,
        resume_run_id=resume_run_id,
    )
