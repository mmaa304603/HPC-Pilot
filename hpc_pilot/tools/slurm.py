"""Operation-specific slurm tools using the configured native API client."""

from __future__ import annotations

from typing import Any

from hpc_pilot.rbac import Role
from hpc_pilot.tools._api import api_tool, client_for, mutation


@api_tool(Role.VIEWER)
def hpc_slurm_ping(*, cluster: str = "default") -> Any:
    """Check Slurm controller daemons via the REST ping endpoint; returns native JSON.

    Credential or HTTP errors mean the check failed, not that controllers are down.
    """
    return client_for("slurm", cluster).query("ping")


@api_tool(Role.VIEWER)
def hpc_slurm_node_status(node: str = "", *, cluster: str = "default") -> Any:
    """List nodes or inspect one via Slurm REST; returns native JSON."""
    return client_for("slurm", cluster).query("nodes", node or None)


@api_tool(Role.VIEWER)
def hpc_slurm_partition_list(name: str = "", *, cluster: str = "default") -> Any:
    """List partitions or inspect one via Slurm REST; returns native JSON."""
    return client_for("slurm", cluster).query("partitions", name or None)


@api_tool(Role.VIEWER)
def hpc_slurm_reservation_list(name: str = "", *, cluster: str = "default") -> Any:
    """List reservations or inspect one via Slurm REST; returns native JSON."""
    return client_for("slurm", cluster).query("reservations", name or None)


@api_tool(Role.VIEWER)
def hpc_slurm_capabilities(*, cluster: str = "default") -> Any:
    """Inspect the deployed Slurm API capabilities."""
    return client_for("slurm", cluster).capabilities()


@api_tool(Role.VIEWER)
def hpc_slurm_schema(*, cluster: str = "default") -> Any:
    """Inspect the deployed Slurm API schema."""
    return client_for("slurm", cluster).schema()


@api_tool(Role.VIEWER)
def hpc_slurm_sdiag(*, cluster: str = "default") -> Any:
    """Read native Slurm diag; availability depends on the server schema."""
    return client_for("slurm", cluster).query("diag")


@api_tool(Role.VIEWER)
def hpc_slurm_fairshare(*, cluster: str = "default") -> Any:
    """Read native Slurm shares; availability depends on the server schema."""
    return client_for("slurm", cluster).query("shares")


@api_tool(Role.VIEWER)
def hpc_slurm_config_show(*, cluster: str = "default") -> Any:
    """Read native Slurm conf; availability depends on the server schema."""
    return client_for("slurm", cluster).query("conf")


@api_tool(Role.VIEWER)
def hpc_slurm_queue(filters: dict[str, Any] | None = None, *, cluster: str = "default") -> Any:
    """Read scheduler jobs with optional native query filters."""
    return client_for("slurm", cluster).query("jobs", **(filters or {}))


@api_tool(Role.VIEWER)
def hpc_slurm_job_status(job_id: str, *, cluster: str = "default") -> Any:
    """Read a Slurm job by its native identifier."""
    return client_for("slurm", cluster).query("jobs", job_id)


@api_tool(Role.VIEWER)
def hpc_slurm_account_list(
    filters: dict[str, Any] | None = None, *, cluster: str = "default"
) -> Any:
    """Read accounting accounts using native filters; requires slurmdb REST support."""
    return client_for("slurm", cluster).accounting_query("accounts", **(filters or {}))


@api_tool(Role.VIEWER)
def hpc_slurm_association_list(
    filters: dict[str, Any] | None = None, *, cluster: str = "default"
) -> Any:
    """Read accounting associations using native filters; requires slurmdb REST support."""
    return client_for("slurm", cluster).accounting_query("associations", **(filters or {}))


@api_tool(Role.VIEWER)
def hpc_slurm_qos_list(filters: dict[str, Any] | None = None, *, cluster: str = "default") -> Any:
    """Read accounting qos using native filters; requires slurmdb REST support."""
    return client_for("slurm", cluster).accounting_query("qos", **(filters or {}))


@api_tool(Role.VIEWER)
def hpc_slurm_accounting(filters: dict[str, Any] | None = None, *, cluster: str = "default") -> Any:
    """Read accounting jobs using native filters; requires slurmdb REST support."""
    return client_for("slurm", cluster).accounting_query("jobs", **(filters or {}))


@api_tool(Role.ADMIN, enabled=False)
def hpc_slurm_node_update(
    node: str, body: dict[str, Any], *, cluster: str = "default", dry_run: bool = True
) -> Any:
    """Preview or apply update_node with a native request body from the deployed schema."""
    return mutation("slurm", cluster, "update_node", node, body, dry_run=dry_run)


@api_tool(Role.ADMIN, enabled=False)
def hpc_slurm_job_update(
    job_id: str, body: dict[str, Any], *, cluster: str = "default", dry_run: bool = True
) -> Any:
    """Preview or apply update_job with a native request body from the deployed schema."""
    return mutation("slurm", cluster, "update_job", job_id, body, dry_run=dry_run)


@api_tool(Role.ADMIN, enabled=False)
def hpc_slurm_job_cancel(job_id: str, *, cluster: str = "default", dry_run: bool = True) -> Any:
    """Preview or cancel a Slurm job. This prototype requires admin role."""
    return mutation("slurm", cluster, "cancel_job", job_id, dry_run=dry_run)


@api_tool(Role.ADMIN, enabled=False)
def hpc_slurm_job_submit(
    body: dict[str, Any], *, cluster: str = "default", dry_run: bool = True
) -> Any:
    """Preview or submit a job using the native Slurm request body."""
    return mutation("slurm", cluster, "submit_job", body, dry_run=dry_run)


@api_tool(Role.ADMIN)
def hpc_slurm_node_inspect(node: str, *, cluster: str = "default") -> Any:
    """Inspect one explicitly authorized node through a trusted host binding."""
    from hpc_pilot.api.operations.executor import execute_bound

    return execute_bound("slurm.node.inspect", cluster, {"node": node}, preview=False)


@api_tool(Role.ADMIN)
def hpc_slurm_node_drain(
    node: str,
    reason: str,
    *,
    cluster: str = "default",
    dry_run: bool = True,
    approval_id: str | None = None,
) -> Any:
    """Preview or request an approved drain of one explicitly authorized node."""
    from hpc_pilot.api.operations.executor import execute_bound

    return execute_bound(
        "slurm.node.drain",
        cluster,
        {"node": node, "reason": reason},
        preview=dry_run,
        approval_id=approval_id,
    )
