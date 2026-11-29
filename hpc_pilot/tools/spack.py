"""Operation-specific spack tools using the configured native API client."""

from __future__ import annotations

from typing import Any

from hpc_pilot.rbac import Role
from hpc_pilot.tools._api import api_tool, client_for, mutation


@api_tool(Role.VIEWER)
def hpc_spack_capabilities(*, cluster: str = "default") -> Any:
    """Inspect Spack gateway capabilities. Profiles are solver configurations, not named
    environments.
    """
    return client_for("spack", cluster).query("capabilities")


@api_tool(Role.VIEWER)
def hpc_spack_profiles(*, cluster: str = "default") -> Any:
    """Inspect Spack gateway profiles. Profiles are solver configurations, not named
    environments.
    """
    return client_for("spack", cluster).query("profiles")


@api_tool(Role.VIEWER)
def hpc_spack_compilers(
    profile_id: str, filters: dict[str, Any] | None = None, *, cluster: str = "default"
) -> Any:
    """Read Spack compilers under an authorized profile with optional native query filters."""
    return client_for("spack", cluster).query("compilers", profile_id=profile_id, **(filters or {}))


@api_tool(Role.VIEWER)
def hpc_spack_packages(
    profile_id: str, filters: dict[str, Any] | None = None, *, cluster: str = "default"
) -> Any:
    """Read Spack packages under an authorized profile with optional native query filters."""
    return client_for("spack", cluster).query("packages", profile_id=profile_id, **(filters or {}))


@api_tool(Role.VIEWER)
def hpc_spack_installations(
    profile_id: str, filters: dict[str, Any] | None = None, *, cluster: str = "default"
) -> Any:
    """Read Spack installations under an authorized profile with optional native query filters."""
    return client_for("spack", cluster).query(
        "installations", profile_id=profile_id, **(filters or {})
    )


@api_tool(Role.VIEWER)
def hpc_spack_modules(
    profile_id: str, filters: dict[str, Any] | None = None, *, cluster: str = "default"
) -> Any:
    """Read Spack modules under an authorized profile with optional native query filters."""
    return client_for("spack", cluster).query("modules", profile_id=profile_id, **(filters or {}))


@api_tool(Role.VIEWER)
def hpc_spack_providers(
    profile_id: str, filters: dict[str, Any] | None = None, *, cluster: str = "default"
) -> Any:
    """Read Spack providers under an authorized profile with optional native query filters."""
    return client_for("spack", cluster).query("providers", profile_id=profile_id, **(filters or {}))


@api_tool(Role.VIEWER)
def hpc_spack_package_info(name: str, profile_id: str, *, cluster: str = "default") -> Any:
    """Inspect package metadata under the selected profile."""
    return client_for("spack", cluster).inspect_package(name, profile_id)


@api_tool(Role.OPERATOR)
def hpc_spack_concretize(
    root_specs: list[str],
    profile_id: str,
    idempotency_key: str,
    *,
    cluster: str = "default",
    dry_run: bool = True,
) -> Any:
    """Preview or start dependency resolution. Reuse the same key for the same request after
    uncertain delivery. Returns an operation, not installed software.
    """
    return mutation(
        "spack",
        cluster,
        "concretize",
        root_specs,
        profile_id,
        idempotency_key=idempotency_key,
        dry_run=dry_run,
    )


@api_tool(Role.VIEWER)
def hpc_spack_operation(operation_id: str, *, cluster: str = "default") -> Any:
    """Read concretization status; queued/running are not success."""
    return client_for("spack", cluster).operation(operation_id)


@api_tool(Role.VIEWER)
def hpc_spack_result(operation_id: str, *, cluster: str = "default") -> Any:
    """Retrieve the result of a completed concretization."""
    return client_for("spack", cluster).result(operation_id)


@api_tool(Role.OPERATOR)
def hpc_spack_operation_cancel(
    operation_id: str, *, cluster: str = "default", dry_run: bool = True
) -> Any:
    """Preview or cancel a gateway operation subject to server ownership checks."""
    return mutation("spack", cluster, "cancel", operation_id, dry_run=dry_run)
