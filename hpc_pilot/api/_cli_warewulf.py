"""Warewulf CLI: argument registration, credentials, and query dispatch."""

from __future__ import annotations

import argparse
import os
from functools import partial
from typing import Any

from hpc_pilot.api import config
from hpc_pilot.api.cli import CommandContext, connection_options, rest_connection, value
from hpc_pilot.api.warewulf import WarewulfClient, read_credentials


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
    url, timeout = rest_connection(args, section, "WAREWULF")
    credentials_file = config.default_credentials_path("warewulf")
    context.secret = os.environ.get("WAREWULF_API_PASSWORD", "")
    if not context.secret and credentials_file.exists():
        context.secret = read_credentials(credentials_file).get("WAREWULF_API_PASSWORD", "")
    user = value(args, section, "user", "WAREWULF_API_USER")
    if not user or not context.secret:
        context.parser.error("Run setup_warewulf first, or provide Warewulf API credentials.")
    client = WarewulfClient(url, user, context.secret, timeout)
    return args.operation_handler(client, args)


def _query(client: WarewulfClient, args: argparse.Namespace, *, resource: str) -> Any:
    return client.query(resource, args.identifier)
