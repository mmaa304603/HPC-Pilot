"""Slurm CLI: argument registration, authentication, and query dispatch."""

from __future__ import annotations

import argparse
from functools import partial
from typing import Any

from hpc_pilot.api.cli import CommandContext, connection_options
from hpc_pilot.api.clients import make_slurm_client
from hpc_pilot.api.slurm import SlurmClient


def register(services: Any) -> None:
    parser = services.add_parser("slurm", help="Read-only Slurm REST queries")
    connection_options(parser)
    parser.add_argument("--api-version", help="Legacy fallback version for both namespaces")
    parser.add_argument("--scheduler-api-version", help="Scheduler version or auto")
    parser.add_argument("--accounting-api-version", help="Accounting version or auto")
    commands = parser.add_subparsers(dest="operation", required=True)
    versions = commands.add_parser("versions", help="List advertised namespace versions")
    versions.add_argument("--namespace", choices=("slurm", "slurmdb"), default="slurm")
    versions.set_defaults(operation_handler=_versions)
    commands.add_parser("capabilities", help="Inspect the selected server API").set_defaults(
        operation_handler=lambda client, args: client.capabilities()
    )
    commands.add_parser("ping", help="Query controller availability").set_defaults(
        operation_handler=partial(_query, resource="ping")
    )
    for resource in ("nodes", "jobs", "partitions", "reservations"):
        command = commands.add_parser(resource, help=f"List or inspect {resource}")
        command.add_argument("identifier", nargs="?")
        command.set_defaults(operation_handler=partial(_query, resource=resource))
    for resource in ("diag", "shares", "conf"):
        commands.add_parser(resource).set_defaults(
            operation_handler=partial(_query, resource=resource)
        )
    accounting = commands.add_parser("accounting", help="Read native Slurm accounting data")
    accounting.add_argument(
        "resource",
        choices=("ping", "jobs", "accounts", "associations", "qos", "users", "clusters", "tres"),
    )
    accounting.add_argument("identifier", nargs="?")
    accounting.set_defaults(operation_handler=_accounting)
    parser.set_defaults(handler=run)


def run(args: argparse.Namespace, section: Any, context: CommandContext) -> dict[str, Any]:
    client = make_slurm_client(section, overrides=vars(args))
    context.secret = client.token
    return args.operation_handler(client, args)


def _versions(client: SlurmClient, args: argparse.Namespace) -> dict[str, Any]:
    return {"versions": client.versions(args.namespace)}


def _query(client: SlurmClient, args: argparse.Namespace, *, resource: str) -> dict[str, Any]:
    return client.query(resource, getattr(args, "identifier", None))


def _accounting(client: SlurmClient, args: argparse.Namespace) -> dict[str, Any]:
    return client.accounting_query(args.resource, args.identifier)
