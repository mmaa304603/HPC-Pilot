"""Read-only API connectivity checks for the prototype services."""

from __future__ import annotations

from typing import Any

from hpc_pilot.tools._api import api_tool, client_for


@api_tool()
def hpc_cluster_health_check(*, cluster: str = "default") -> dict[str, Any]:
    """Check service API access. Reachability does not establish node or solver health."""
    components = {}
    for service, resource in (("slurm", "ping"), ("warewulf", "nodes"), ("spack", "capabilities")):
        try:
            result = client_for(service, cluster).query(resource)
            components[service] = {"status": "reachable", "response": result}
        except (ValueError, RuntimeError, OSError) as exc:
            components[service] = {"status": "unavailable", "error": str(exc)}
    return {
        "cluster": cluster,
        "overall": "reachable"
        if all(c["status"] == "reachable" for c in components.values())
        else "degraded",
        "components": components,
    }
