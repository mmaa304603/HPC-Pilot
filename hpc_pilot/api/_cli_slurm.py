"""Slurm CLI: argument registration, authentication, and query dispatch."""

from __future__ import annotations

import argparse
import os
import pwd
from functools import partial
from typing import Any

from hpc_pilot.api import config
from hpc_pilot.api.cli import CommandContext, connection_options, rest_connection, value
from hpc_pilot.api.slurm import SlurmAPIError, SlurmClient, user_token


def register(services: Any) -> None:
    parser = services.add_parser("slurm", help="Read-only Slurm REST queries")
    connection_options(parser)
    parser.add_argument("--api-version", help="Override the configured API version")
    commands = parser.add_subparsers(dest="operation", required=True)
    commands.add_parser("versions", help="List scheduler API versions").set_defaults(
        operation_handler=_versions
    )
    commands.add_parser("ping", help="Query controller availability").set_defaults(
        operation_handler=partial(_query, resource="ping")
    )
    for resource in ("nodes", "jobs", "partitions"):
        command = commands.add_parser(resource, help=f"List or inspect {resource}")
        command.add_argument("identifier", nargs="?")
        command.set_defaults(operation_handler=partial(_query, resource=resource))
    parser.set_defaults(handler=run)


def run(args: argparse.Namespace, section: Any, context: CommandContext) -> dict[str, Any]:
    url, timeout = rest_connection(args, section, "SLURM")
    user = value(args, section, "user", "SLURM_USER") or pwd.getpwuid(os.geteuid()).pw_name
    context.secret = os.environ.get("SLURM_JWT", "")
    if not context.secret:
        context.secret = user_token(user, str(config.SLURM_CONF))
    version = value(args, section, "api_version", "SLURM_API_VERSION")
    client = SlurmClient(
        url, context.secret, user, None if version in ("", "auto") else version, timeout
    )
    return args.operation_handler(client, args)


def _versions(client: SlurmClient, args: argparse.Namespace) -> dict[str, Any]:
    return {"versions": client.versions()}


def _query(client: SlurmClient, args: argparse.Namespace, *, resource: str) -> dict[str, Any]:
    if not client.api_version:
        versions = client.versions()
        if not versions:
            raise SlurmAPIError("The server exposes no scheduler API versions.")
        client.api_version = versions[-1]
    return client.query(resource, getattr(args, "identifier", None))
