"""Version-pinned adapter for discovery and private environment concretization."""

from __future__ import annotations

import hashlib
import json
import re
import tempfile
import threading
from pathlib import Path

import yaml

from hpc_pilot.api.spack_server.models import ServiceError
from hpc_pilot.api.spack_server.runner import run


def matches_release(output: str, expected: str) -> bool:
    """Spack appends a Git commit when its repository is readable by the caller."""
    return re.fullmatch(re.escape(expected) + r"(?: \([0-9a-f]{7,}\))?", output.strip()) is not None


def safe_text(value):
    text = str(value)
    text = re.sub(r"(?:https?|file)://\S+", "[redacted-url]", text)
    text = re.sub(r"(?<![\w])/(?:[^\s,;\]}]+)", "[redacted-path]", text)
    text = re.sub(r"(?i)(token|password|secret|credential)\s*[:=]\s*\S+", r"\1=[redacted]", text)
    return text[:2048]


def sanitize(value):
    if isinstance(value, dict):
        return {
            str(k): sanitize(v)
            for k, v in value.items()
            if not re.search(r"(?i)token|password|secret|prefix|path|url", str(k))
        }
    if isinstance(value, list):
        return [sanitize(item) for item in value]
    return safe_text(value) if isinstance(value, str) else value


def normalize_node(node, dag_hash=None):
    return sanitize(
        {
            key: node[key]
            for key in (
                "name",
                "version",
                "compiler",
                "arch",
                "parameters",
                "external",
                "dependencies",
            )
            if key in node
        }
    ) | {
        "hash": dag_hash or node.get("hash"),
        "external": bool(node.get("external")),
    }


class Backend:
    def __init__(self, settings):
        self.settings = settings
        self.slots = threading.BoundedSemaphore(settings.concurrency)

    def prepare(self, workspace, profile, specs=None, request=None):
        # Administrator profile data is serialized into each workspace, so queued
        # requests retain their selected configuration even if settings are edited.
        manifest = {
            "specs": specs or [],
            "view": False,
            "packages": profile.packages,
            "compilers:": profile.compilers,
            "repos:": [str(path) for path in profile.repositories],
            "upstreams:": profile.upstreams,
            "modules:": profile.modules,
            "bootstrap": {"enable": False, "root": str(self.settings.bootstrap_root)},
            "config": {
                "install_tree": {"root": str(self.settings.store)},
                "misc_cache": str(workspace / "cache"),
                "source_cache": str(workspace / "sources"),
                "build_stage": [str(workspace / "stage")],
                "test_stage": str(workspace / "tests"),
            },
            "concretizer": {"reuse": profile.reuse},
        }
        if request:
            manifest["concretizer"]["unify"] = {
                "true": True,
                "false": False,
                "when_possible": "when_possible",
            }[request.unify]
            if request.reuse == "fresh":
                manifest["concretizer"]["reuse"] = False
        # Profile constraints are requirements rather than preferences.
        packages = json.loads(json.dumps(manifest["packages"]))
        for name, constraint in profile.constraints.items():
            options = packages.setdefault(name, {})
            old = options.get("require", [])
            options["require"] = ([old] if isinstance(old, str) else list(old)) + [constraint]
        manifest["packages"] = packages
        (workspace / "spack.yaml").write_text(yaml.safe_dump({"spack": manifest}))

    def execute(self, workspace, argv, cancel, timeout=None):
        return run(
            self.settings,
            ["--color=never", "-D", str(workspace), *argv],
            workspace,
            cancel,
            timeout=timeout,
        )

    def inspect(self, workspace, payload, cancel):
        (workspace / "inspection.json").write_text(json.dumps(payload))
        output = self.execute(
            workspace, ["python", str(Path(__file__).with_name("_inspect.py"))], cancel
        )
        return json.loads(output)

    def version(self):
        with tempfile.TemporaryDirectory(dir=self.settings.state_dir) as directory:
            result = run(
                self.settings, ["--version"], Path(directory), threading.Event(), timeout=10
            ).strip()
        if not matches_release(result, self.settings.spack_version):
            raise ServiceError(503, "unsupported_version", "Gateway requires Spack 0.23.1.")
        return self.settings.spack_version

    def solver_ready(self, profile):
        with tempfile.TemporaryDirectory(dir=self.settings.state_dir) as directory:
            workspace = Path(directory)
            self.prepare(workspace, profile)
            try:
                return bool(
                    self.inspect(workspace, {"action": "solver"}, threading.Event())["ready"]
                )
            except ServiceError:
                return False

    def query(self, profile, kind, **filters):
        if not self.slots.acquire(blocking=False):
            raise ServiceError(429, "busy", "Discovery concurrency limit reached.")
        try:
            with tempfile.TemporaryDirectory(dir=self.settings.state_dir) as directory:
                workspace = Path(directory)
                self.prepare(workspace, profile)
                cancel = threading.Event()
                if kind == "architectures":
                    gateway = self.execute(workspace, ["arch"], cancel).strip()
                    return {"gateway": safe_text(gateway), "targets": profile.targets}
                if kind == "compilers":
                    output = self.execute(workspace, ["compiler", "list"], cancel)
                    values = sorted(
                        set(re.findall(r"[A-Za-z][A-Za-z0-9_-]*@[A-Za-z0-9_.-]+", output))
                    )
                    return {
                        "items": [
                            {"name": v.split("@")[0], "version": v.split("@")[1]} for v in values
                        ]
                    }
                if kind == "providers":
                    return {
                        "items": self.inspect(
                            workspace,
                            {"action": "providers", "virtual": filters["virtual"]},
                            cancel,
                        )
                    }
                if kind == "packages":
                    names = self.inspect(
                        workspace, {"action": "packages", "names": profile.allowed_roots}, cancel
                    )
                    return sorted(
                        {
                            name
                            for name in names
                            if name in profile.allowed_roots
                            and filters.get("query", "").lower() in name.lower()
                        }
                    )
                if kind == "package":
                    name = filters["name"]
                    if name not in profile.allowed_roots:
                        raise ServiceError(404, "not_found", "Package is unavailable.")
                    return sanitize(
                        self.inspect(workspace, {"action": "package", "name": name}, cancel)
                    )
                if kind in ("installations", "modules"):
                    data = self.inspect(workspace, {"action": "installations"}, cancel)
                    if not isinstance(data, list):
                        raise ValueError("Unexpected find format")
                    nodes = [
                        normalize_node(node) | {"installed": True}
                        for node in data
                        if node.get("name") in profile.allowed_roots
                    ]
                    if kind == "installations":
                        return sorted(
                            [
                                node
                                for node in nodes
                                if not filters.get("name") or node["name"] == filters["name"]
                            ],
                            key=lambda v: v["hash"],
                        )
                    dag_hash = filters["installation_id"]
                    if not any(node["hash"] == dag_hash for node in nodes):
                        raise ServiceError(404, "not_found", "Installation is unavailable.")
                    output = self.execute(
                        workspace, ["module", filters["system"], "find", "/" + dag_hash], cancel
                    )
                    return {
                        "installation_id": dag_hash,
                        "system": filters["system"],
                        "items": [safe_text(line) for line in output.splitlines() if line.strip()],
                    }
                if kind == "configuration-summary":
                    # Constructed from approved fields, never raw config get output.
                    return {
                        "targets": profile.targets,
                        "constraints": profile.constraints,
                        "reuse": profile.reuse,
                        "revision": profile.revision,
                        "external_packages": sorted(
                            name
                            for name, value in profile.packages.items()
                            if isinstance(value, dict) and value.get("externals")
                        ),
                    }
                raise ServiceError(404, "not_found", "Unknown discovery operation.")
        except (ValueError, KeyError, TypeError):
            raise ServiceError(
                503, "invalid_backend_output", "Unsupported Spack response format."
            ) from None
        finally:
            self.slots.release()

    def concretize(self, workspace, profile, request, cancel):
        while not self.slots.acquire(timeout=0.1):
            if cancel.is_set():
                raise ServiceError(409, "cancelled", "Operation cancelled.")
        try:
            return self._concretize(workspace, profile, request, cancel)
        finally:
            self.slots.release()

    def _concretize(self, workspace, profile, request, cancel):
        self.prepare(workspace, profile, request.root_specs, request)
        self.inspect(
            workspace,
            {
                "action": "validate",
                "specs": request.root_specs,
                "allowed_roots": profile.allowed_roots,
            },
            cancel,
        )
        self.execute(workspace, ["concretize"], cancel)
        self.inspect(
            workspace,
            {
                "action": "verify",
                "allowed_roots": profile.allowed_roots,
                "constraints": profile.constraints,
                "targets": profile.targets,
            },
            cancel,
        )
        lock = (workspace / "spack.lock").read_bytes()
        if len(lock) > self.settings.output_bytes:
            raise ServiceError(503, "artifact_limit", "Lockfile exceeds the artifact size limit.")
        data = json.loads(lock)
        if data.get("_meta", {}).get("lockfile-version") != 5:
            raise ServiceError(503, "unsupported_lockfile", "Unsupported lockfile format.")
        nodes = data["concrete_specs"]
        normalized = [normalize_node(node, key) for key, node in nodes.items()]
        installed_data = self.inspect(workspace, {"action": "installations"}, cancel)
        installed = {node["hash"] for node in installed_data}
        for node in normalized:
            node["installed"] = node["hash"] in installed
        edges = [
            {
                "from": key,
                "to": dep["hash"],
                "types": dep.get("parameters", {}).get("deptypes", []),
                "virtuals": dep.get("parameters", {}).get("virtuals", []),
            }
            for key, node in nodes.items()
            for dep in node.get("dependencies", [])
        ]
        return {
            "roots": sanitize(data["roots"]),
            "nodes": normalized,
            "edges": edges,
            "profile_revision": profile.revision,
            "spack_version": self.settings.spack_version,
            "reuse_policy": profile.reuse if request.reuse == "site_default" else False,
            "lockfile_sha256": hashlib.sha256(lock).hexdigest(),
            "manifest_sha256": hashlib.sha256((workspace / "spack.yaml").read_bytes()).hexdigest(),
        }
