"""Warewulf CLI: argument registration, credentials, and query dispatch."""

from __future__ import annotations

import argparse
from functools import partial
from typing import Any

from hpc_pilot.api.cli import CommandContext, connection_options
from hpc_pilot.api.clients import MissingCredentialsError, make_warewulf_client
from hpc_pilot.api.warewulf import WarewulfClient


def register(services: Any) -> None:
    parser = services.add_parser("warewulf", help="Read-only Warewulf REST queries")
    connection_options(parser)
    commands = parser.add_subparsers(dest="operation", required=True)
    for resource in ("nodes", "profiles", "images", "overlays"):
        command = commands.add_parser(resource, help=f"List or inspect {resource}")
        command.add_argument("identifier", nargs="?")
        command.set_defaults(operation_handler=partial(_query, resource=resource))
    parser.set_defaults(handler=run)


def run(args: argparse.Namespace, section: Any, context: CommandContext) -> Any:
    try:
        client = make_warewulf_client(section, overrides=vars(args))
    except MissingCredentialsError as exc:
        context.parser.error(str(exc))
    context.secret = client.password
    return args.operation_handler(client, args)


def _query(client: WarewulfClient, args: argparse.Namespace, *, resource: str) -> Any:
    return client.query(resource, args.identifier)
