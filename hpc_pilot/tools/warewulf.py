"""Operation-specific warewulf tools using the configured native API client."""

from __future__ import annotations

from typing import Any

from hpc_pilot.rbac import Role
from hpc_pilot.tools._api import api_tool, client_for, mutation


@api_tool(Role.VIEWER)
def hpc_warewulf_node_status(name: str = "", *, cluster: str = "default") -> Any:
    """List Warewulf nodes or inspect one resource."""
    return client_for("warewulf", cluster).query("nodes", name or None)


@api_tool(Role.VIEWER)
def hpc_warewulf_profile_list(name: str = "", *, cluster: str = "default") -> Any:
    """List Warewulf profiles or inspect one resource."""
    return client_for("warewulf", cluster).query("profiles", name or None)


@api_tool(Role.VIEWER)
def hpc_warewulf_image_list(name: str = "", *, cluster: str = "default") -> Any:
    """List Warewulf images or inspect one resource."""
    return client_for("warewulf", cluster).query("images", name or None)


@api_tool(Role.VIEWER)
def hpc_warewulf_overlay_list(name: str = "", *, cluster: str = "default") -> Any:
    """List Warewulf overlays or inspect one resource."""
    return client_for("warewulf", cluster).query("overlays", name or None)


@api_tool(Role.VIEWER)
def hpc_warewulf_capabilities(*, cluster: str = "default") -> Any:
    """Inspect the deployed Warewulf API capabilities."""
    return client_for("warewulf", cluster).capabilities()


@api_tool(Role.VIEWER)
def hpc_warewulf_schema(*, cluster: str = "default") -> Any:
    """Inspect the deployed Warewulf API schema."""
    return client_for("warewulf", cluster).schema()


@api_tool(Role.VIEWER)
def hpc_warewulf_node_raw(node: str, *, cluster: str = "default") -> Any:
    """Read Warewulf node raw; returns native JSON."""
    return client_for("warewulf", cluster).node_raw(node)


@api_tool(Role.VIEWER)
def hpc_warewulf_node_fields(node: str, *, cluster: str = "default") -> Any:
    """Read Warewulf node fields; returns native JSON."""
    return client_for("warewulf", cluster).node_fields(node)


@api_tool(Role.VIEWER)
def hpc_warewulf_node_overlays(node: str, *, cluster: str = "default") -> Any:
    """Read Warewulf node overlays; returns native JSON."""
    return client_for("warewulf", cluster).node_overlays(node)


@api_tool(Role.VIEWER)
def hpc_warewulf_overlay_file(
    overlay: str, path: str, render: str | None = None, *, cluster: str = "default"
) -> Any:
    """Read an overlay file; optionally render its template for a node."""
    return client_for("warewulf", cluster).overlay_file(overlay, path, render=render)


@api_tool(Role.ADMIN)
def hpc_warewulf_node_create(
    name: str, body: dict[str, Any], *, cluster: str = "default", dry_run: bool = True
) -> Any:
    """Preview or apply create_node; body must include the native node envelope. Creates are
    create-only.
    """
    return mutation("warewulf", cluster, "create_node", name, body, dry_run=dry_run)


@api_tool(Role.ADMIN)
def hpc_warewulf_node_update(
    name: str, body: dict[str, Any], *, cluster: str = "default", dry_run: bool = True
) -> Any:
    """Preview or patch a node using the native node envelope."""
    return mutation("warewulf", cluster, "update_node", name, body, dry_run=dry_run)


@api_tool(Role.ADMIN)
def hpc_warewulf_profile_create(
    name: str, body: dict[str, Any], *, cluster: str = "default", dry_run: bool = True
) -> Any:
    """Preview or apply create_profile; body must include the native profile envelope. Creates
    are create-only.
    """
    return mutation("warewulf", cluster, "create_profile", name, body, dry_run=dry_run)


@api_tool(Role.ADMIN)
def hpc_warewulf_profile_update(
    name: str, body: dict[str, Any], *, cluster: str = "default", dry_run: bool = True
) -> Any:
    """Preview or patch a profile using the native profile envelope."""
    return mutation("warewulf", cluster, "update_profile", name, body, dry_run=dry_run)


@api_tool(Role.ADMIN)
def hpc_warewulf_image_import(
    name: str, body: dict[str, Any], *, cluster: str = "default", dry_run: bool = True
) -> Any:
    """Preview or import an OCI image with native uri/nohttps/user/password fields."""
    return mutation("warewulf", cluster, "import_image", name, body, dry_run=dry_run)


@api_tool(Role.ADMIN)
def hpc_warewulf_image_build(
    name: str, force: bool = False, *, cluster: str = "default", dry_run: bool = True
) -> Any:
    """Preview or build an existing image; does not execute customization commands."""
    return mutation("warewulf", cluster, "build_image", name, force=force, dry_run=dry_run)


@api_tool(Role.ADMIN)
def hpc_warewulf_overlay_write(
    overlay: str,
    path: str,
    content: str,
    create_only: bool = True,
    *,
    cluster: str = "default",
    dry_run: bool = True,
) -> Any:
    """Preview or write overlay text. Set create_only=false to replace an existing file; build
    separately.
    """
    return mutation(
        "warewulf",
        cluster,
        "write_overlay_file",
        overlay,
        path,
        content,
        create_only=create_only,
        dry_run=dry_run,
    )


@api_tool(Role.ADMIN)
def hpc_warewulf_overlay_build(node: str, *, cluster: str = "default", dry_run: bool = True) -> Any:
    """Preview or build the system/runtime overlays assigned to one node. Requires an explicit
    node.
    """
    if not node.strip():
        raise ValueError("An explicit node is required to build overlays.")
    return mutation("warewulf", cluster, "build_overlays", node, dry_run=dry_run)
