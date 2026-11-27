"""Spack terminal interface using the shared API CLI conventions."""

from __future__ import annotations

from hpc_pilot.api.cli import rest_connection
from hpc_pilot.api.spack import SpackClient, access_token


def register(services):
    parser = services.add_parser("spack", help="Spack discovery and staged concretization")
    parser.add_argument("--url", help="HTTPS gateway or localhost SSH tunnel address")
    parser.add_argument("--timeout", type=float)
    commands = parser.add_subparsers(dest="operation", required=True)
    for name in ("health", "capabilities", "profiles"):
        commands.add_parser(name)
    for name in (
        "architectures",
        "compilers",
        "providers",
        "packages",
        "package",
        "installations",
        "modules",
        "configuration-summary",
    ):
        command = commands.add_parser(name)
        command.add_argument("--profile", required=True)
        if name in ("packages", "installations"):
            command.add_argument("--query" if name == "packages" else "--name", default="")
            command.add_argument("--limit", type=int, default=20)
            command.add_argument("--cursor")
        elif name == "package":
            command.add_argument("name")
        elif name == "providers":
            command.add_argument("--virtual", default="mpi")
        elif name == "modules":
            command.add_argument("installation_id")
            command.add_argument("--system", choices=("lmod", "tcl"), default="lmod")
    command = commands.add_parser("concretize")
    command.add_argument("--profile", required=True)
    command.add_argument("--spec", action="append", required=True)
    command.add_argument(
        "--unify", choices=("true", "false", "when_possible"), default="when_possible"
    )
    command.add_argument("--reuse", choices=("site_default", "fresh"), default="site_default")
    command.add_argument("--idempotency-key")
    command.add_argument("--wait", action="store_true")
    command.add_argument("--deadline", type=float, default=300)
    for name in ("operation", "result", "cancel", "manifest", "lockfile", "diagnostics"):
        command = commands.add_parser(name)
        command.add_argument("operation_id")
        if name in ("manifest", "lockfile", "diagnostics"):
            command.add_argument("--output", required=True)
    parser.set_defaults(handler=run)


def run(args, section, context):
    url, timeout = rest_connection(args, section, "SPACK")
    context.secret = access_token()
    client = SpackClient(url, context.secret, timeout)
    operation = args.operation
    if operation == "concretize":
        result = client.concretize(
            args.spec,
            args.profile,
            unify=args.unify,
            reuse=args.reuse,
            idempotency_key=args.idempotency_key,
        )
        return client.wait(result["operation_id"], deadline=args.deadline) if args.wait else result
    if operation in ("operation", "result", "cancel"):
        return getattr(client, operation)(args.operation_id)
    if operation in ("manifest", "lockfile", "diagnostics"):
        return client.download(args.operation_id, operation, args.output)
    if operation == "package":
        return client.inspect_package(args.name, args.profile)
    filters = {
        k: getattr(args, k)
        for k in ("query", "name", "limit", "cursor", "virtual", "installation_id", "system")
        if hasattr(args, k)
    }
    return client.query(operation, profile_id=getattr(args, "profile", None), **filters)
