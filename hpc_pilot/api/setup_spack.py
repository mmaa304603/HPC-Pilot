"""Validate or install the Spack gateway on its approved Linux service host."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import pwd
import secrets
import shlex
import subprocess
import sys
import time
from pathlib import Path

from hpc_pilot.api import config
from hpc_pilot.api.spack import SpackClient
from hpc_pilot.api.warewulf import read_credentials

ACCOUNT = "hpc-spack-api"
SERVER_CONFIG = Path("/etc/hpc-pilot/spack-api/server.yaml")
UNIT = Path("/etc/systemd/system/hpc-pilot-spack-api.service")


class SetupError(Exception):
    """An actionable diagnostic containing no configuration or credential values."""


def check_server_imports(python: Path, account) -> None:
    """Check interpreter access and imports as the actual service account."""
    try:
        subprocess.run(
            [str(python), "-c", "import hpc_pilot.api.spack_server.app, uvicorn"],
            cwd="/",
            user=account.pw_uid,
            group=account.pw_gid,
            extra_groups=[],
            env={"PATH": "/usr/bin:/bin", "PYTHONNOUSERSITE": "1"},
            capture_output=True,
            check=True,
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError):
        raise SetupError(
            "The hpc-spack-api account cannot execute Python or import the server. "
            "Install Python and HPC Pilot outside private home directories "
            "(see spack_server/README.md), then run setup with that interpreter. "
            "The interpreter target and its parent directories must also be accessible"
        ) from None


def unit_text(python: Path, settings_path: Path, state: Path, port: int) -> str:
    def quote(value):
        value = str(value)
        if any(c in value for c in "\n\r\x00"):
            raise ValueError("Invalid service path.")
        return (
            '"'
            + value.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%").replace("$", "$$")
            + '"'
        )

    command = " ".join(
        quote(v)
        for v in (
            python,
            "-m",
            "hpc_pilot.api.spack_server",
            "--config",
            settings_path,
            "--port",
            port,
        )
    )
    return f"""[Unit]
Description=HPC Pilot Spack gateway
After=network.target

[Service]
Type=exec
User={ACCOUNT}
Group={ACCOUNT}
ExecStart={command}
WorkingDirectory={str(state).replace("%", "%%")}
Restart=on-failure
RestartSec=3
UMask=0077
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=read-only
PrivateTmp=yes
PrivateDevices=yes
ReadWritePaths={quote(state)}
RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6
IPAddressDeny=any
IPAddressAllow=localhost
MemoryMax=4G
CPUQuota=200%
TasksMax=128
KillMode=control-group
TimeoutStopSec=30

[Install]
WantedBy=multi-user.target
"""


def preserve_principals(source: dict, installed: Path) -> dict:
    """Keep generated identities when reapplying the administrator's API YAML.

    An explicitly supplied principal may change policy but cannot silently replace
    an existing token hash. Deprovisioning/rotation remains an explicit admin task.
    """
    import copy

    import yaml

    source = copy.deepcopy(source)
    requested = source.setdefault("principals", [])
    if not isinstance(requested, list):
        raise ValueError("Spack principals must be a list.")
    if installed.exists():
        existing = yaml.safe_load(installed.read_text())
        if not isinstance(existing, dict) or not isinstance(existing.get("principals"), list):
            raise ValueError("Installed Spack configuration has invalid principals.")
        for principal in existing["principals"]:
            entry = next((p for p in requested if p["name"] == principal["name"]), None)
            if entry is None:
                requested.append(principal)
            elif entry["token_sha256"] != principal["token_sha256"]:
                raise ValueError("Refusing to replace an existing principal token hash.")
    return source


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cluster", help="Named API cluster")
    parser.add_argument(
        "--profile",
        action="append",
        required=True,
        help="Profile granted to the invoking user's API credential; repeat as needed",
    )
    parser.add_argument(
        "--apply", action="store_true", help="Install account/config/unit and start service"
    )
    args = parser.parse_args(argv)
    stage = "checking Python"
    changes_started = False
    try:
        # Direct module execution can bypass the package's requires-python check.
        if sys.version_info < (3, 11):  # noqa: UP036
            raise SetupError(
                "Python 3.11 or newer is required; select the virtualenv Python explicitly."
            )
        stage = "importing setup dependencies"
        import yaml

        from hpc_pilot.api.spack_server.backend import matches_release
        from hpc_pilot.api.spack_server.config import load_settings

        stage = "reading client settings"
        client_settings = config.load_config(cluster=args.cluster)
        port = config.setup_port(client_settings["spack"]["url"])
        # Validate a private candidate before applying host changes. Credentials
        # are associated with a Linux user for provisioning, not inferred over HTTP.
        stage = "resolving the invoking user"
        username = (
            config.invoking_user()
            if args.apply or os.environ.get("SUDO_USER")
            else pwd.getpwuid(os.getuid()).pw_name
        )
        credentials_path = Path(
            client_settings["spack"]["credentials_file"] or config.default_credentials_path("spack")
        )
        stage = "reading server configuration and credentials"
        source = config.server_settings(cluster=args.cluster)
        source = preserve_principals(source, SERVER_CONFIG)
        principals = source.setdefault("principals", [])
        matching = next((p for p in principals if p["name"] == username), None)
        token = ""
        if credentials_path.exists():
            token = read_credentials(credentials_path).get("SPACK_API_TOKEN", "")
        if matching:
            if not token or hashlib.sha256(token.encode()).hexdigest() != matching["token_sha256"]:
                raise ValueError(
                    "Existing identity requires its matching private credential; "
                    "refusing replacement."
                )
            if set(matching["profiles"]) != set(args.profile):
                raise ValueError(
                    "Requested profiles differ from the existing identity; "
                    "edit host policy explicitly."
                )
        else:
            token = token or secrets.token_urlsafe(32)
            principals.append(
                {
                    "name": username,
                    "token_sha256": hashlib.sha256(token.encode()).hexdigest(),
                    "profiles": args.profile,
                    "role": "operator",
                    "artifacts": True,
                    "expires_at": time.time() + 30 * 86400,
                }
            )
        import tempfile

        stage = "validating server configuration and repository paths"
        with tempfile.TemporaryDirectory(prefix="spack-setup-") as folder:
            candidate = Path(folder) / "server.yaml"
            candidate.write_text(yaml.safe_dump(source))
            settings = load_settings(candidate)
        stage = "checking the Spack executable version"
        version = subprocess.run(
            [str(settings.executable), "--version"],
            capture_output=True,
            text=True,
            timeout=10,
            check=True,
        ).stdout.strip()
        if not matches_release(version, settings.spack_version):
            raise SetupError("The configured executable must report Spack 0.23.1.")
        python = Path(sys.executable).absolute()
        if not args.apply:
            print(
                json.dumps(
                    {
                        "valid": True,
                        "spack_version": settings.spack_version,
                        "port": port,
                        "profiles": args.profile,
                        "service_account": ACCOUNT,
                        "next_step": "Rerun with sudo and --apply to install the service.",
                    },
                    indent=2,
                )
            )
            return 0
        if os.geteuid() != 0:
            raise ValueError("Installation requires sudo from a regular Linux account.")
        stage = "creating the service account"
        try:
            account = pwd.getpwnam(ACCOUNT)
        except KeyError:
            changes_started = True
            subprocess.run(
                [
                    "useradd",
                    "--system",
                    "--user-group",
                    "--home-dir",
                    str(settings.state_dir),
                    "--shell",
                    "/sbin/nologin",
                    ACCOUNT,
                ],
                capture_output=True,
                check=True,
            )
            account = pwd.getpwnam(ACCOUNT)
        stage = "checking Python access and imports as the service account"
        check_server_imports(python, account)
        stage = "preparing the service state directory"
        if settings.state_dir.exists():
            metadata = settings.state_dir.stat()
            if metadata.st_uid != account.pw_uid or metadata.st_mode & 0o077:
                raise ValueError(
                    "Existing state directory must be private and owned by the service account."
                )
        changes_started = True
        config.ensure_directory(settings.state_dir, account.pw_uid, account.pw_gid)
        stage = "writing service configuration and systemd unit"
        if not SERVER_CONFIG.parent.parent.exists():
            SERVER_CONFIG.parent.parent.mkdir(mode=0o755)
        config.ensure_directory(SERVER_CONFIG.parent, 0, account.pw_gid)
        SERVER_CONFIG.parent.chmod(0o750)
        config.atomic_write(SERVER_CONFIG, yaml.safe_dump(source), 0o640, 0, account.pw_gid)
        config.atomic_write(
            UNIT, unit_text(python, SERVER_CONFIG, settings.state_dir, port), 0o644, 0, 0
        )
        stage = "writing client credentials and settings"
        owner = pwd.getpwnam(username)
        config.ensure_directory(credentials_path.parent, owner.pw_uid, owner.pw_gid)
        config.atomic_write(
            credentials_path,
            f"export SPACK_API_TOKEN={shlex.quote(token)}\n",
            0o600,
            owner.pw_uid,
            owner.pw_gid,
        )
        selected = config.config_path()
        config.update_config(
            selected,
            "spack",
            {"url": f"127.0.0.1:{port}"},
            uid=owner.pw_uid,
            gid=owner.pw_gid,
            cluster=args.cluster,
        )
        stage = "reloading systemd"
        subprocess.run(["systemctl", "daemon-reload"], capture_output=True, check=True)
        stage = "starting the service"
        subprocess.run(["systemctl", "enable", "--now", UNIT.name], capture_output=True, check=True)
        subprocess.run(["systemctl", "restart", UNIT.name], capture_output=True, check=True)
        stage = "verifying service health (check journalctl -u hpc-pilot-spack-api.service)"
        client = SpackClient(f"http://127.0.0.1:{port}", token, timeout=2)
        for attempt in range(20):
            try:
                client.query("capabilities")
                client.query("compilers", profile_id=args.profile[0])
                break
            except RuntimeError:
                if attempt == 19:
                    raise
                time.sleep(0.5)
        print(f"Spack gateway verified. Private client credential: {credentials_path}")
        return 0
    except Exception as exc:
        # Avoid echoing configuration, subprocess output, or credentials from failures.
        detail = str(exc).rstrip(".") if isinstance(exc, SetupError) else type(exc).__name__
        if isinstance(exc, subprocess.CalledProcessError):
            detail += f" (exit status {exc.returncode})"
        outcome = (
            "Applied changes may remain; correct the cause and rerun."
            if changes_started
            else "No host service changes were applied."
        )
        print(
            f"Spack setup failed while {stage}: {detail}. {outcome}",
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
