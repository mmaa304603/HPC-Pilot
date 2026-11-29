"""System CLI subcommands: health, warewulf, spack, ansible."""

from __future__ import annotations

import argparse
import json
from typing import Any

from hpc_pilot._cli_base import _get_actor, _confirm, _invoke_cli, ensure_home
from hpc_pilot.rbac import get_role


def health_command(args: argparse.Namespace) -> int:
    ensure_home()
    result, code = _invoke_cli("hpc_cluster_health_check", {}, get_role(), _get_actor(), cli_args=args)
    if result is not None:
        print(result)
    return code


def warewulf_command(args: argparse.Namespace) -> int:
    ensure_home()
    result, code = _invoke_cli("hpc_warewulf_node_status", {}, get_role(), _get_actor(), cli_args=args)
    if result is not None:
        if getattr(args, "json", False):
            print(json.dumps(json.loads(result), indent=2))
        else:
            print(result)
    return code


def spack_command(args: argparse.Namespace) -> int:
    ensure_home()
    role = get_role()
    actor = _get_actor()
    action = getattr(args, "action", None) or "profiles"
    tool_args = {} if action == "profiles" else {"profile_id": args.profile}
    result, code = _invoke_cli(f"hpc_spack_{action}", tool_args, role, actor, cli_args=args)
    if result is not None:
        print(json.dumps(json.loads(result), indent=2) if getattr(args, "json", False) else result)
    return code


def ansible_command(args: argparse.Namespace) -> int:
    ensure_home()
    role = get_role()
    apply_flag: bool = getattr(args, "apply", False)
    yes_flag: bool = getattr(args, "yes", False)
    check_flag: bool = getattr(args, "check", False)
    dry_run = not apply_flag
    limit: str | None = getattr(args, "limit", None)
    tool_args: dict[str, Any] = {
        "playbook": args.playbook, "limit": limit, "check": check_flag, "dry_run": dry_run,
    }

    if dry_run:
        result, code = _invoke_cli("hpc_ansible_playbook_run", tool_args, role, _get_actor(), dry_run=True, cli_args=args)
        if result is not None:
            print(result)
            print("\nUse --apply to execute. Add --yes to skip confirmation.")
        return code

    if not yes_flag and not _confirm(f"Run playbook '{args.playbook}'?"):
        print("Aborted.")
        return 0

    tool_args["dry_run"] = False
    result, code = _invoke_cli("hpc_ansible_playbook_run", tool_args, role, _get_actor(), dry_run=False, cli_args=args)
    if result is not None:
        print(result)
    return code
