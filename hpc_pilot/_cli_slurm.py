"""Grouped Slurm reads through the same RBAC/audit dispatcher as agent tools."""

from __future__ import annotations

import argparse
import json
import sys

from hpc_pilot._cli_base import _get_actor, _invoke_cli, ensure_home
from hpc_pilot.rbac import get_role


def _options(parser: argparse.ArgumentParser) -> None:
    # Suppress defaults so options at a deeper level do not erase parent values.
    parser.add_argument("--cluster", default=argparse.SUPPRESS, help="Target cluster")
    parser.add_argument(
        "--json", action="store_true", default=argparse.SUPPRESS, help="Pretty-print native JSON"
    )


def register(subcommands: argparse._SubParsersAction) -> None:
    parser = subcommands.add_parser("slurm", help="Slurm API queries with RBAC and auditing")
    _options(parser)
    operations = parser.add_subparsers(dest="slurm_operation", required=True)
    for name, tool, parameter in (
        ("ping", "ping", None),
        ("nodes", "node_status", "node"),
        ("partitions", "partition_list", "name"),
        ("reservations", "reservation_list", "name"),
        ("capabilities", "capabilities", None),
        ("schema", "schema", None),
        ("diag", "sdiag", None),
        ("shares", "fairshare", None),
        ("conf", "config_show", None),
    ):
        command = operations.add_parser(name, help=f"Read Slurm {name}")
        _options(command)
        if parameter:
            command.add_argument(parameter, nargs="?", default="")
        command.set_defaults(func=slurm_command, slurm_tool=tool, slurm_parameter=parameter)

    jobs = operations.add_parser("jobs", help="List jobs or inspect one job")
    _options(jobs)
    jobs.add_argument("job_id", nargs="?")
    jobs.add_argument("--filters", default="{}", help="Native query filters as a JSON object")
    jobs.set_defaults(func=slurm_command, slurm_tool="queue", slurm_parameter=None)

    accounting = operations.add_parser("accounting", help="Read Slurm accounting data")
    _options(accounting)
    resources = accounting.add_subparsers(dest="slurm_resource", required=True)
    for name, tool in (
        ("jobs", "accounting"),
        ("accounts", "account_list"),
        ("associations", "association_list"),
        ("qos", "qos_list"),
    ):
        command = resources.add_parser(name, help=f"Read accounting {name}")
        _options(command)
        command.add_argument("--filters", default="{}", help="Native query filters as JSON")
        command.set_defaults(func=slurm_command, slurm_tool=tool, slurm_parameter=None)


def slurm_command(args: argparse.Namespace) -> int:
    ensure_home()
    tool_args = {}
    tool = args.slurm_tool
    if args.slurm_parameter:
        tool_args[args.slurm_parameter] = getattr(args, args.slurm_parameter)
    if hasattr(args, "filters"):
        try:
            filters = json.loads(args.filters)
            if not isinstance(filters, dict):
                raise ValueError("--filters must contain a JSON object")
            if getattr(args, "job_id", None):
                if filters:
                    raise ValueError("--filters cannot be combined with a job ID")
                tool = "job_status"
                tool_args["job_id"] = args.job_id
            else:
                tool_args["filters"] = filters
        except ValueError as exc:
            print(f"Input error: {exc}", file=sys.stderr)
            return 2
    result, code = _invoke_cli(
        f"hpc_slurm_{tool}", tool_args, get_role(), _get_actor(), cli_args=args
    )
    if result is not None:
        print(json.dumps(json.loads(result), indent=2) if getattr(args, "json", False) else result)
    return code
