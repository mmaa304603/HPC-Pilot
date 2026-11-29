#!/usr/bin/env python3
"""
HPC Pilot CLI — command-line interface for HPC cluster management.

AI agent commands (require ANTHROPIC_API_KEY):
    hpc-pilot chat           Interactive AI chat session
    hpc-pilot chat -q TEXT   Single AI query, non-interactive
    hpc-pilot shell          Shell session (alias for chat with --actor/--role)

Setup commands:
    hpc-pilot setup          Create ~/.hpc-pilot/ directory and default config
    hpc-pilot setup-hermes   Install Hermes Agent plugin (symlink)
    hpc-pilot config set     Set Hermes Agent configuration
    hpc-pilot config list    Show Hermes Agent configuration

Direct cluster commands (no API key needed):
    hpc-pilot health         Check cluster health
    hpc-pilot slurm ping     Check Slurm controllers through REST
    hpc-pilot slurm nodes    Show Slurm node status
    hpc-pilot slurm jobs     Show job queue
    hpc-pilot warewulf       Show Warewulf node status
    hpc-pilot spack          Spack profile and software queries
    hpc-pilot ansible        Run an Ansible playbook (dry-run by default)
    hpc-pilot version        Show version information
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable

from hpc_pilot._cli_admin import (
    approve_command,
    audit_prune_command,
    config_command,
    self_evolve_command,
    self_evolve_create_pr_command,
    setup_command,
    setup_hermes_command,
    version_command,
)
from hpc_pilot._cli_base import (  # noqa: F401 — re-exported for tests
    config_file,
    ensure_home,
    home_dir,
    init_config,
)
from hpc_pilot._cli_chat import chat_command, cron_command, shell_command, tui_command
from hpc_pilot._cli_daemon import daemon_command
from hpc_pilot._cli_gateway import gateway_command, webui_command
from hpc_pilot._cli_slurm import register as register_slurm_commands
from hpc_pilot._cli_system import ansible_command, health_command, spack_command, warewulf_command


def _add_cluster_arg(p: argparse.ArgumentParser) -> None:
    """Add a --cluster argument to *p* so it shows up in the subcommand's --help."""
    p.add_argument(
        "--cluster",
        default=None,
        help="Target cluster (default from config, or $HPC_PILOT_CLUSTER)",
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="hpc-pilot",
        description="HPC Pilot — AI agent for HPC cluster management",
    )
    parser.add_argument(
        "--cluster",
        default=None,
        help="Target cluster (default from config, or $HPC_PILOT_CLUSTER)",
    )
    subs = parser.add_subparsers(dest="command", help="Available commands")

    # chat
    chat_p = subs.add_parser("chat", help="Start interactive AI chat")
    _add_cluster_arg(chat_p)
    chat_p.add_argument("-q", "--query", help="Single query")
    chat_p.add_argument("-m", "--model", help="Model name")
    chat_p.add_argument("--resume", metavar="SESSION-ID", help="Resume a previous session")
    chat_p.add_argument(
        "--list-sessions",
        action="store_true",
        dest="list_sessions",
        help="List saved sessions",
    )
    chat_p.set_defaults(func=chat_command)

    # shell
    shell_p = subs.add_parser("shell", help="Start shell session (alias for chat with --role)")
    _add_cluster_arg(shell_p)
    shell_p.add_argument("--actor", default="cli-user", help="Operator identity")
    shell_p.add_argument("--role", default="operator", help="RBAC role")
    shell_p.set_defaults(func=shell_command)

    # tui
    tui_p = subs.add_parser("tui", help="Start text-based UI dashboard")
    tui_p.add_argument(
        "--cluster",
        default=None,
        help="Target cluster (default from config, or $HPC_PILOT_CLUSTER)",
    )
    tui_p.set_defaults(func=tui_command)

    # gateway
    gw_p = subs.add_parser("gateway", help="Gateway service control (Telegram + Discord)")
    _add_cluster_arg(gw_p)
    gw_p.add_argument("--start", action="store_true")
    gw_p.add_argument("--stop", action="store_true")
    gw_p.add_argument("--status", action="store_true")
    gw_p.add_argument("--setup", action="store_true")
    gw_p.add_argument("--port", type=int, default=8000)
    gw_p.add_argument("--host", default="127.0.0.1")
    gw_p.set_defaults(func=gateway_command)

    # daemon
    daemon_p = subs.add_parser(
        "daemon",
        help="Start/stop all services (gateway + webui + health monitor) as a daemon",
    )
    _add_cluster_arg(daemon_p)
    daemon_p.add_argument("--start", action="store_true", help="Start the daemon")
    daemon_p.add_argument("--stop", action="store_true", help="Stop the daemon")
    daemon_p.add_argument("--status", action="store_true", help="Check daemon status")
    daemon_p.add_argument(
        "--port", type=int, default=0, help="Web UI port (default: 8000, or $HPC_PILOT_PORT)"
    )
    daemon_p.add_argument("--host", default="127.0.0.1", help="Web UI host (default: 127.0.0.1)")
    daemon_p.add_argument(
        "--interval", type=int, default=300, help="Health check interval in seconds (default: 300)"
    )
    daemon_p.set_defaults(func=daemon_command)

    # webui
    webui_p = subs.add_parser("webui", help="Launch web UI (FastAPI)")
    _add_cluster_arg(webui_p)
    webui_p.add_argument("--start", action="store_true", help="Start the web UI")
    webui_p.add_argument(
        "--port", type=int, default=0, help="Port (default: 8000, or $HPC_PILOT_PORT)"
    )
    webui_p.add_argument("--host", default="127.0.0.1", help="Host (default: 127.0.0.1)")
    webui_p.set_defaults(func=webui_command)

    # setup
    setup_p = subs.add_parser("setup", help="Initialize configuration directory")
    _add_cluster_arg(setup_p)
    setup_p.set_defaults(func=setup_command)

    # health
    health_p = subs.add_parser("health", help="Check service API access")
    _add_cluster_arg(health_p)
    health_p.set_defaults(func=health_command)

    register_slurm_commands(subs)

    # warewulf
    ww_p = subs.add_parser("warewulf", help="Show Warewulf node status")
    _add_cluster_arg(ww_p)
    ww_p.add_argument("--json", action="store_true", help="Emit machine-readable JSON")
    ww_p.set_defaults(func=warewulf_command)

    # spack
    spack_p = subs.add_parser("spack", help="Spack queries")
    _add_cluster_arg(spack_p)
    spack_p.add_argument(
        "--json", action="store_true", help="Emit machine-readable JSON"
    )
    spack_subs = spack_p.add_subparsers(dest="action")
    spack_subs.add_parser("profiles", help="List authorized solver profiles")
    for operation in ("packages", "installations", "compilers", "modules", "providers"):
        command = spack_subs.add_parser(operation, help=f"Read {operation} for a profile")
        command.add_argument("--profile", required=True, help="Gateway profile ID")
    spack_p.set_defaults(func=spack_command)

    # ansible
    ansible_p = subs.add_parser("ansible", help="Run an Ansible playbook")
    _add_cluster_arg(ansible_p)
    ansible_p.add_argument("playbook", help="Path to playbook YAML")
    ansible_p.add_argument("--limit", help="Host limit")
    ansible_p.add_argument("--apply", action="store_true", help="Apply changes (default: dry-run)")
    ansible_p.add_argument("--yes", action="store_true", help="Skip confirmation prompt")
    ansible_p.add_argument("--check", action="store_true", help="Ansible check mode")
    ansible_p.set_defaults(func=ansible_command)

    # cron (scheduled monitoring)
    cron_p = subs.add_parser("cron", help="Scheduled cluster health monitoring")
    cron_p.add_argument(
        "--interval", type=int, default=300, help="Polling interval in seconds (default: 300)"
    )
    cron_p.add_argument(
        "--cluster",
        default=None,
        help="Target cluster (default from config, or $HPC_PILOT_CLUSTER)",
    )
    cron_p.set_defaults(func=cron_command)

    # approve
    approve_p = subs.add_parser("approve", help="Approve or reject out-of-band approval requests")
    _add_cluster_arg(approve_p)
    approve_p.add_argument("request_id", nargs="?", help="Approval request ID")
    approve_p.add_argument("--reject", action="store_true", help="Reject instead of approve")
    approve_p.add_argument(
        "--list", action="store_true", dest="list_approvals", help="List pending approvals"
    )
    approve_p.set_defaults(func=approve_command)

    # version
    version_p = subs.add_parser("version", help="Show version")
    _add_cluster_arg(version_p)
    version_p.set_defaults(func=version_command)

    # self-evolve
    evolve_p = subs.add_parser(
        "self-evolve",
        help="Generate a new tool, register it, and run tests (no git/PR)",
    )
    evolve_p.add_argument("tool_name", help="Name for the new tool")
    evolve_p.add_argument("--description", required=True, help="Human-readable description")
    evolve_p.add_argument("--code", required=True, help="Python function body for the tool")
    evolve_p.add_argument("--test-code", required=True, dest="test_code", help="Pytest test code")
    evolve_p.add_argument("--schema", default="{}", help="JSON schema for input parameters")
    evolve_p.add_argument(
        "--role", default="VIEWER", help="RBAC role (VIEWER/OPERATOR/ADMIN/SUPERADMIN)"
    )
    evolve_p.add_argument(
        "--dry-run", action="store_true", dest="dry_run", help="Preview without writing"
    )
    _add_cluster_arg(evolve_p)
    evolve_p.set_defaults(func=self_evolve_command)
    evolve_pr_p = subs.add_parser(
        "self-evolve-create-pr",
        help="Commit, push, and open a PR for an evolved tool",
    )
    evolve_pr_p.add_argument("tool_name", help="Name of the evolved tool")
    evolve_pr_p.add_argument(
        "--description", default="", help="Human-readable description for the PR body"
    )
    evolve_pr_p.add_argument(
        "--dry-run", action="store_true", dest="dry_run", help="Preview without pushing"
    )
    _add_cluster_arg(evolve_pr_p)
    evolve_pr_p.set_defaults(func=self_evolve_create_pr_command)

    # config
    config_p = subs.add_parser("config", help="Get or set Hermes Agent configuration values")
    config_subs = config_p.add_subparsers(dest="action")
    config_set_p = config_subs.add_parser(
        "set", help="Set a config value (e.g. providers.local.base_url)"
    )
    config_set_p.add_argument("key", help="Config key path")
    config_set_p.add_argument("value", help="Config value")
    config_set_p.set_defaults(func=config_command)
    config_get_p = config_subs.add_parser("get", help="Show full configuration")
    config_get_p.add_argument("key", nargs="?", help="Config key (optional, shows all if omitted)")
    config_get_p.set_defaults(func=config_command)
    config_list_p = config_subs.add_parser("list", help="Show full configuration")
    config_list_p.set_defaults(func=config_command)
    config_show_p = config_subs.add_parser("show", help="Show full configuration")
    config_show_p.set_defaults(func=config_command)

    config_reload_p = config_subs.add_parser(
        "reload",
        help="Reload configuration from config.yaml (cluster cache, audit sinks, rate limiter)",
    )
    config_reload_p.set_defaults(func=config_command)
    _add_cluster_arg(config_p)
    config_p.set_defaults(func=config_command)

    # audit-prune
    audit_prune_p = subs.add_parser(
        "audit-prune",
        help="Remove audit log entries older than N days",
    )
    audit_prune_p.add_argument(
        "--older-than",
        type=int,
        default=90,
        help="Remove entries older than this many days (default: 90)",
    )
    _add_cluster_arg(audit_prune_p)
    audit_prune_p.set_defaults(func=audit_prune_command)

    # setup-hermes
    setup_hermes_p = subs.add_parser(
        "setup-hermes",
        help="Install the HPC-Pilot Hermes Agent plugin",
    )
    _add_cluster_arg(setup_hermes_p)
    setup_hermes_p.set_defaults(func=setup_hermes_command)

    args = parser.parse_args(argv)

    if not args.command:
        args.func = chat_command

    func: Callable[[argparse.Namespace], int] | None = getattr(args, "func", None)
    if func is not None:
        return func(args)

    parser.print_help()
    return 1


if __name__ == "__main__":
    sys.exit(main())
