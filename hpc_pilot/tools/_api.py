"""Cluster-scoped API connections and common service-tool presentation.

Credentials are resolved by api.clients, including configured local Slurm JWT
issuance. Operations use HTTP without process-wide service overrides or CLI fallback.
"""

from __future__ import annotations

import functools
import inspect
import json
from collections.abc import Callable
from typing import Any, get_args, get_origin, get_type_hints

from hpc_pilot.api import clients
from hpc_pilot.api.config import default_credentials_path, expand_path, load_config, service_url
from hpc_pilot.audit import _redact
from hpc_pilot.rbac import Role
from hpc_pilot.tools._registry import hpc_tool


def service_settings(service: str, cluster: str = "default") -> dict[str, Any]:
    settings = dict(load_config(cluster=cluster).get(service, {}))
    settings.pop("accounting", None)
    if settings and service != "slurm" and not settings.get("credentials_file"):
        settings["credentials_file"] = str(default_credentials_path(service))
    if service == "slurm" and not settings.get("user"):
        import os
        import pwd

        settings["user"] = pwd.getpwuid(os.geteuid()).pw_name
    allowed = {"url", "user", "timeout", "credentials_file"}
    if service == "slurm":
        allowed |= {
            "api_version",
            "scheduler_api_version",
            "accounting_api_version",
            "allow_local_token",
        }
    if settings.keys() - allowed:
        raise ValueError(f"Unexpected {service} settings for cluster {cluster!r}.")
    required = ["url"]
    if service != "slurm":
        required.append("credentials_file")
    if service in ("slurm", "warewulf"):
        required.append("user")
    for key in required:
        if not isinstance(settings.get(key), str) or not settings[key].strip():
            raise ValueError(f"Configure API clusters.{cluster}.{service}.client.{key} first.")
    settings["url"] = service_url(settings["url"])
    if settings.get("credentials_file"):
        credential_path = expand_path(settings["credentials_file"])
        if not credential_path.is_absolute():
            raise ValueError("credentials_file must be absolute or start with '~'.")
        settings["credentials_file"] = str(credential_path)
    return settings


def client_for(service: str, cluster: str = "default") -> Any:
    factories = {
        "slurm": clients.make_slurm_client,
        "warewulf": clients.make_warewulf_client,
        "spack": clients.make_spack_client,
    }
    return factories[service](service_settings(service, cluster), environ={})


def mutation(
    service: str, cluster: str, operation: str, *args: Any, dry_run: bool = True, **kwargs: Any
) -> Any:
    """Preview locally or send one explicitly selected native operation."""
    if service == "slurm":
        raise PermissionError(
            "Generic Slurm mutations are internal-only; use an authenticated typed operation."
        )
    if not isinstance(dry_run, bool):
        raise ValueError("dry_run must be a boolean.")
    settings = service_settings(service, cluster)
    if dry_run:
        return _redact(
            {
                "dry_run": True,
                "cluster": cluster,
                "service": service,
                "url": settings["url"],
                "operation": operation,
                "arguments": list(args),
                "parameters": kwargs,
                "note": "Preview only; server capabilities and payload acceptance are unverified.",
            }
        )
    return getattr(client_for(service, cluster), operation)(*args, **kwargs)


def api_tool(
    role: Role = Role.VIEWER,
    *,
    enabled: bool = True,
) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Register a fixed Python operation with JSON arguments and strict dispatch.

    This describes tool arguments only; native service payloads remain objects.
    """

    def decorate(fn: Callable[..., Any]) -> Callable[..., Any]:
        signature = inspect.signature(fn)
        hints = get_type_hints(fn)
        properties: dict[str, Any] = {}
        required: list[str] = []
        for name, parameter in signature.parameters.items():
            hint = hints.get(name, str)
            if type(None) in get_args(hint):
                hint = next(t for t in get_args(hint) if t is not type(None))
            base = get_origin(hint) or hint
            kind = {str: "string", bool: "boolean", int: "integer", dict: "object", list: "array"}[
                base
            ]
            prop: dict[str, Any] = {"type": kind}
            if kind == "array":
                prop["items"] = {"type": "string"}
            if parameter.default is inspect.Parameter.empty:
                required.append(name)
            elif parameter.default is not None:
                prop["default"] = parameter.default
            properties[name] = prop

        @functools.wraps(fn)
        def checked(*args: Any, **kwargs: Any) -> Any:
            try:
                bound = signature.bind(*args, **kwargs)
            except TypeError as exc:
                raise ValueError(str(exc)) from None
            bound.apply_defaults()
            for name, value in bound.arguments.items():
                if value is None and signature.parameters[name].default is None:
                    continue
                expected = {
                    "string": str,
                    "boolean": bool,
                    "integer": int,
                    "object": dict,
                    "array": list,
                }[properties[name]["type"]]
                if type(value) is not expected:
                    raise ValueError(f"{name} must be a {properties[name]['type']}.")
                if expected is list and any(not isinstance(v, str) for v in value):
                    raise ValueError(f"{name} must contain strings.")
            return fn(*args, **kwargs)

        def handler(args: dict[str, Any], tools: Any) -> str:
            supplied = dict(args)
            # Hermes supplies dry_run to reads as well as writes.
            if "dry_run" not in signature.parameters:
                supplied.pop("dry_run", None)
            result = _redact({"result": checked(**supplied)})["result"]
            return json.dumps(result, ensure_ascii=False)

        return hpc_tool(
            name=fn.__name__,
            role=role,
            enabled=enabled,
            handler=handler,
            schema={
                "description": inspect.getdoc(fn) or "",
                "input_schema": {
                    "type": "object",
                    "properties": properties,
                    "required": required,
                    "additionalProperties": False,
                },
            },
        )(checked)

    return decorate
