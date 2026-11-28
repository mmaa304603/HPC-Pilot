"""Shared CLI entry point: configuration, service dispatch, JSON, and errors."""

from __future__ import annotations

import argparse
import configparser
import json
import sys
from dataclasses import dataclass, field

from hpc_pilot.api import config
from hpc_pilot.api.slurm import SlurmAPIError
from hpc_pilot.api.spack import SpackAPIError
from hpc_pilot.api.warewulf import WarewulfAPIError


@dataclass
class CommandContext:
    """Keep parser errors and credential redaction consistent across services."""

    parser: argparse.ArgumentParser
    secret: str = field(default="", repr=False)


def connection_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--url", help="Service address (hostname/IP and optional port); HTTP is the default"
    )
    parser.add_argument("--user", help="Override the configured service user")
    parser.add_argument("--timeout", type=float, help="Override the request timeout")


def main(argv: list[str] | None = None) -> int:
    # Load services after shared helpers are defined; services import them here.
    from hpc_pilot.api import _cli_slurm, _cli_spack, _cli_warewulf

    parser = argparse.ArgumentParser(
        prog="hpc-pilot-api", description="Use HPC service adapters directly (no LLM required)."
    )
    parser.add_argument(
        "--config",
        help="Settings file (default: <HPC_PILOT_HOME>/api/config.ini)",
    )
    services = parser.add_subparsers(dest="service", required=True)
    settings_command = services.add_parser("config", help="Manage local API settings")
    settings_operations = settings_command.add_subparsers(dest="operation", required=True)
    settings_operations.add_parser(
        "init", help="Create the default settings file without overwriting an existing file"
    )
    for service in (_cli_slurm, _cli_warewulf, _cli_spack):
        service.register(services)
    args = parser.parse_args(argv)
    context = CommandContext(parser)
    try:
        path = config.config_path(args.config)
        if args.service == "config":
            config.update_config(path)
            print(f"API settings: {path}")
            return 0
        settings = config.load_config(args.config)
        result = args.handler(args, settings[args.service], context)
        print(json.dumps(result, indent=2))
        return 0
    except (
        SlurmAPIError,
        SpackAPIError,
        WarewulfAPIError,
        ValueError,
        OSError,
        configparser.Error,
    ) as exc:
        message = str(exc).replace(context.secret, "[redacted]") if context.secret else str(exc)
        print(f"Error: {message}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
