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
    for name in ("schema", "capabilities", "node-raw", "node-fields", "node-overlays"):
        command = commands.add_parser(name, help=f"Read Warewulf {name}")
        if name.startswith("node-"):
            command.add_argument("identifier")
        command.set_defaults(operation_handler=_inspect)
    command = commands.add_parser("overlay-file", help="Read an overlay file or render a template")
    command.add_argument("identifier", help="Overlay name")
    command.add_argument("path", help="File path within the overlay")
    command.add_argument("--render", metavar="NODE", help="Render the template for a node")
    command.set_defaults(operation_handler=_inspect)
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


def _inspect(client: WarewulfClient, args: argparse.Namespace) -> Any:
    method = getattr(client, args.operation.replace("-", "_"))
    if args.operation == "overlay-file":
        return method(args.identifier, args.path, render=args.render)
    if args.operation.startswith("node-"):
        return method(args.identifier)
    return method()
