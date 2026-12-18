"""Shared client construction and credential resolution, independent of the CLI.

Pass a service settings mapping for the selected cluster. Explicit ``credentials``
are authoritative (no environment/file fallback); ``environ={}`` also isolates
connection settings from process-wide overrides. No factory changes os.environ.
"""

from __future__ import annotations

import math
import os
import pwd
from collections.abc import Callable, Mapping
from functools import partial
from typing import Any, TypeVar

from hpc_pilot.api import config
from hpc_pilot.api.slurm import (
    SlurmAPIError,
    SlurmClient,
    SlurmConfigurationError,
    user_token,
    version_setting,
)
from hpc_pilot.api.spack import SpackAPIError, SpackClient
from hpc_pilot.api.warewulf import WarewulfClient, read_credentials

_Client = TypeVar("_Client")


class MissingCredentialsError(ValueError):
    """Credentials must be supplied before constructing a client."""


def _settings(
    service: str,
    settings: Mapping[str, Any] | None,
    overrides: Mapping[str, Any] | None,
    environ: Mapping[str, str] | None,
) -> tuple[dict[str, Any], Mapping[str, str]]:
    environment = os.environ if environ is None else environ
    selected = dict(config.load_config()[service] if settings is None else settings)
    prefix = service.upper()
    for name, variable in (
        ("url", f"{prefix}_REST_URL"),
        ("user", "SLURM_USER" if service == "slurm" else f"{prefix}_API_USER"),
        ("api_version", f"{prefix}_API_VERSION"),
    ):
        if environment.get(variable):
            selected[name] = environment[variable]
    if service == "slurm":
        for name in ("scheduler_api_version", "accounting_api_version"):
            if environment.get(f"SLURM_{name.upper()}"):
                selected[name] = environment[f"SLURM_{name.upper()}"]
    selected.update({k: v for k, v in (overrides or {}).items() if v is not None})
    selected["url"] = config.service_url(selected["url"])
    selected["timeout"] = float(selected.get("timeout", 10))
    if not math.isfinite(selected["timeout"]) or selected["timeout"] <= 0:
        raise ValueError("Timeout must be a positive, finite number.")
    return selected, environment


def _secret(
    service: str,
    key: str,
    settings: Mapping[str, Any],
    credentials: Mapping[str, str] | None,
    environment: Mapping[str, str],
) -> str:
    if credentials is not None:
        return credentials.get(key, "")
    if environment.get(key):
        return environment[key]
    configured = settings.get("credentials_file", "").strip()
    path = (
        config.expand_path(configured) if configured else config.default_credentials_path(service)
    )
    if configured or path.exists():
        return read_credentials(path).get(key, "")
    return ""


def _construct(client_type: Callable[..., _Client], *args: Any, secret: str) -> _Client:
    # Constructor errors must also be safe before the CLI receives the client.
    try:
        return client_type(*args)
    except (ValueError, RuntimeError) as exc:
        raise type(exc)(str(exc).replace(secret, "[redacted]")) from None


def make_slurm_client(
    settings: Mapping[str, Any] | None = None,
    *,
    overrides: Mapping[str, Any] | None = None,
    credentials: Mapping[str, str] | None = None,
    environ: Mapping[str, str] | None = None,
) -> SlurmClient:
    try:
        selected, environment = _settings("slurm", settings, overrides, environ)
        versions = {
            key: version_setting(selected.get(key))
            for key in ("api_version", "scheduler_api_version", "accounting_api_version")
        }
    except (ValueError, TypeError):
        raise SlurmConfigurationError(
            "Invalid Slurm URL, timeout, or API version configuration."
        ) from None
    user = selected.get("user", "").strip() or pwd.getpwuid(os.geteuid()).pw_name
    allow_local = str(selected.get("allow_local_token", "true")).lower()
    if allow_local not in ("true", "false", "yes", "no", "1", "0", "on", "off"):
        raise SlurmConfigurationError("allow_local_token must be a boolean.")
    external = (
        credentials is not None
        or bool(environment.get("SLURM_JWT"))
        or bool(selected.get("credentials_file", "").strip())
    )
    if not external and allow_local in ("true", "yes", "1", "on"):
        # Fresh per client, held only in memory. Never renew by replaying a request.
        token = user_token(user, str(config.SLURM_CONF))
    else:
        token = _secret("slurm", "SLURM_JWT", selected, credentials, environment)
        if not token:
            raise SlurmAPIError(
                "Provide a Slurm JWT in the selected credentials; "
                "local token issuance is disabled for this authentication source.",
                code="credentials_missing",
            )
    return _construct(
        partial(
            SlurmClient,
            scheduler_api_version=versions["scheduler_api_version"],
            accounting_api_version=versions["accounting_api_version"],
        ),
        selected["url"],
        token,
        user,
        None if versions["api_version"] == "auto" else versions["api_version"],
        selected["timeout"],
        secret=token,
    )


def make_warewulf_client(
    settings: Mapping[str, Any] | None = None,
    *,
    overrides: Mapping[str, Any] | None = None,
    credentials: Mapping[str, str] | None = None,
    environ: Mapping[str, str] | None = None,
) -> WarewulfClient:
    selected, environment = _settings("warewulf", settings, overrides, environ)
    password = _secret("warewulf", "WAREWULF_API_PASSWORD", selected, credentials, environment)
    user = selected.get("user", "").strip()
    if not user or not password:
        raise MissingCredentialsError(
            "Run setup_warewulf first, or provide Warewulf API credentials."
        )
    return _construct(
        WarewulfClient, selected["url"], user, password, selected["timeout"], secret=password
    )


def make_spack_client(
    settings: Mapping[str, Any] | None = None,
    *,
    overrides: Mapping[str, Any] | None = None,
    credentials: Mapping[str, str] | None = None,
    environ: Mapping[str, str] | None = None,
) -> SpackClient:
    selected, environment = _settings("spack", settings, overrides, environ)
    token = _secret("spack", "SPACK_API_TOKEN", selected, credentials, environment)
    if not token:
        raise SpackAPIError("Provide SPACK_API_TOKEN or a private spack.env credential file.")
    return _construct(SpackClient, selected["url"], token, selected["timeout"], secret=token)
