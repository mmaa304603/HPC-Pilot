"""Local API settings, runtime paths, and safe configuration writes."""

from __future__ import annotations

import copy
import math
import os
import pwd
import re
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import yaml

SLURM_CONF = Path("/etc/slurm/slurm.conf")
SLURM_SERVICE_USER = "slurmrestd"


def service_url(value: str) -> str:
    """Accept host[:port][/path]; add HTTP internally when no scheme is supplied."""
    if "://" not in value:
        value = f"http://{value}"
    url = urlsplit(value)
    if (
        url.scheme not in ("http", "https")
        or not url.hostname
        or url.username is not None
        or url.password is not None
        or url.query
        or url.fragment
        or url.port == 0
        or any(c.isspace() or ord(c) < 32 for c in value)
    ):
        raise ValueError(
            "Invalid service address; use host:port or an HTTP(S) URL "
            "without credentials, query, or fragment."
        )
    return value.rstrip("/")


def setup_port(value: str) -> int:
    """Automatic server setup stays local, regardless of remote client support."""
    url = urlsplit(service_url(value))
    if url.scheme != "http" or url.hostname not in ("127.0.0.1", "localhost") or url.path:
        raise ValueError("Automatic setup requires a local address such as 127.0.0.1:<port>.")
    return url.port or 80


def client_home() -> Path:
    """Resolve the caller's home, including when a setup command runs under sudo."""
    if os.geteuid() == 0 and os.environ.get("SUDO_USER"):
        return Path(pwd.getpwnam(os.environ["SUDO_USER"]).pw_dir)
    return Path.home()


def client_directory(home: Path | None = None) -> Path:
    """Main HPC Pilot runtime directory, shared with the rest of the application."""
    return expand_path(
        os.environ.get("HPC_PILOT_HOME", (home or client_home()) / ".hpc-pilot"), home
    )


def api_directory(home: Path | None = None) -> Path:
    return client_directory(home) / "api"


def default_credentials_path(service: str, home: Path | None = None) -> Path:
    if not service or any(c not in "abcdefghijklmnopqrstuvwxyz0123456789_-" for c in service):
        raise ValueError("Invalid service name for a credentials file.")
    return api_directory(home) / "credentials" / f"{service}.env"


def expand_path(value: str | Path, home: Path | None = None) -> Path:
    text = str(value)
    if text == "~" or text.startswith("~/"):
        return (home or client_home()) / text[2:]
    return Path(text).expanduser()


def config_path(*, home: Path | None = None) -> Path:
    """Return the user's last selected YAML; never search for alternative files."""
    selection = api_directory(home) / "active-config"
    if selection.exists():
        value = selection.read_text().strip()
        if not value or "\n" in value or not Path(value).is_absolute():
            raise ValueError("Invalid API configuration selection; run 'config use PATH' again.")
        return Path(value)
    return api_directory(home) / "api.yaml"


def use_config(path: str | Path) -> Path:
    """Validate an existing user-owned YAML and remember its path without copying it."""
    selected = expand_path(path).absolute()
    if selected.suffix not in (".yaml", ".yml") or any(c in str(selected) for c in "\r\n"):
        raise ValueError("Select an existing .yaml or .yml configuration file.")
    load_document(selected)
    uid, gid = os.getuid(), os.getgid()
    if os.geteuid() == 0 and os.environ.get("SUDO_USER"):
        owner = pwd.getpwnam(os.environ["SUDO_USER"])
        uid, gid = owner.pw_uid, owner.pw_gid
    selection = api_directory() / "active-config"
    ensure_directory(selection.parent, uid, gid)
    atomic_write(selection, str(selected) + "\n", 0o600, uid, gid)
    return selected


def _defaults() -> dict[str, Any]:
    return yaml.safe_load(Path(__file__).with_name("api.example.yaml").read_text())


def validate_document(document: Any) -> dict[str, Any]:
    """Validate the shared structure without importing server-only dependencies."""
    if not isinstance(document, dict) or document.keys() - {"default_cluster", "clusters"}:
        raise ValueError("API YAML must contain only default_cluster and clusters.")
    clusters = document.get("clusters")
    if not isinstance(clusters, dict) or not clusters:
        raise ValueError("API clusters must be a non-empty mapping.")
    if document.get("default_cluster", "default") not in clusters:
        raise ValueError("API default_cluster is not configured.")
    defaults = _defaults()["clusters"]["default"]
    for name, services in clusters.items():
        if (
            not isinstance(name, str)
            or not name
            or any(
                c not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-"
                for c in name
            )
        ):
            raise ValueError("API cluster names must use letters, digits, underscores or dashes.")
        if not isinstance(services, dict) or services.keys() - defaults.keys():
            raise ValueError(f"API cluster {name!r} must contain service mappings.")
        for service, sections in services.items():
            if not isinstance(sections, dict) or sections.keys() - {"client", "server"}:
                raise ValueError(f"{name}.{service}: use client and server sections.")
            client = sections.get("client", {})
            server = sections.get("server", {})
            if not isinstance(client, dict) or client.keys() - defaults[service]["client"].keys():
                raise ValueError(f"{name}.{service}: unsupported client settings.")
            if not isinstance(server, dict):
                raise ValueError(f"{name}.{service}.server must be a mapping.")
            if service != "spack":
                allowed = {"accounting"} if service == "slurm" else set()
                if server.keys() - allowed:
                    raise ValueError(f"{name}.{service}: unsupported server settings.")
                if "accounting" in server and not isinstance(server["accounting"], bool):
                    raise ValueError("slurm.server.accounting must be a boolean.")
            for key, value in client.items():
                if key == "timeout":
                    if isinstance(value, bool) or not isinstance(value, (int, float)):
                        raise ValueError("Client timeout must be a number.")
                    if not math.isfinite(value) or value <= 0:
                        raise ValueError("Client timeout must be positive and finite.")
                elif key == "allow_local_token":
                    if not isinstance(value, bool):
                        raise ValueError("allow_local_token must be a boolean.")
                elif not isinstance(value, str):
                    raise ValueError(f"Client {key} must be a string.")
                elif (
                    service == "slurm"
                    and key in ("api_version", "scheduler_api_version", "accounting_api_version")
                    and value.strip() not in ("", "auto")
                    and not re.fullmatch(r"v\d+\.\d+\.\d+", value.strip())
                ):
                    raise ValueError(f"{key} must be auto or have the form v0.0.XX.")
            service_url(client.get("url", defaults[service]["client"]["url"]))
    return document


def load_document(path: str | Path | None = None, *, home: Path | None = None) -> dict[str, Any]:
    selected = expand_path(path, home).absolute() if path is not None else config_path(home=home)
    if selected.suffix not in (".yaml", ".yml"):
        raise ValueError("API configuration must be a .yaml or .yml file.")
    if selected.exists():
        try:
            document = yaml.safe_load(selected.read_text())
        except yaml.YAMLError:
            raise ValueError(f"Invalid API YAML: {selected}") from None
    else:
        raise ValueError(
            f"API configuration does not exist: {selected}. "
            "Create your YAML from api.example.yaml and run 'config use PATH', "
            "or run 'config init' to create defaults at this path."
        )
    return validate_document(document)


def cluster_settings(document: dict[str, Any], cluster: str | None = None) -> tuple[str, dict]:
    name = cluster or document.get("default_cluster", "default")
    if name not in document["clusters"]:
        raise ValueError(f"Unknown API cluster: {name!r}.")
    return name, document["clusters"][name]


def load_config(
    path: str | Path | None = None, *, home: Path | None = None, cluster: str | None = None
) -> dict[str, dict[str, Any]]:
    """Client view of the single API document; no application config is consulted."""
    document = load_document(path, home=home)
    name, services = cluster_settings(document, cluster)
    defaults = _defaults()["clusters"]["default"]
    result = {}
    for service, sections in services.items():
        client = {**defaults[service]["client"], **sections.get("client", {})}
        if not client["credentials_file"].strip():
            credential = default_credentials_path(service, home)
            if name != "default":
                credential = credential.parent / name / credential.name
            if name != "default" and not (service == "slurm" and client["allow_local_token"]):
                client["credentials_file"] = str(credential.absolute())
        else:
            client["credentials_file"] = str(
                expand_path(client["credentials_file"], home).absolute()
            )
        # Retain the setup caller's flattened view; client factories ignore accounting.
        if service == "slurm":
            client["accounting"] = sections.get("server", {}).get("accounting", False)
        result[service] = client
    return result


def server_settings(path: str | Path | None = None, *, cluster: str | None = None) -> dict:
    _, services = cluster_settings(load_document(path), cluster)
    source = services.get("spack", {}).get("server")
    if not source:
        raise ValueError("Configure spack.server in the API YAML before server setup.")
    return copy.deepcopy(source)


def ensure_directory(path: Path, uid: int, gid: int) -> None:
    """Create each missing runtime directory privately and with the intended owner."""
    missing = []
    current = path
    while not current.exists():
        if current.is_symlink():
            raise ValueError(f"Runtime directory must not be a symlink: {current}")
        missing.append(current)
        current = current.parent
    if any(parent.is_symlink() for parent in (path, *path.parents)):
        raise ValueError(f"Runtime directory must not contain symlinks: {path}")
    for directory in reversed(missing):
        directory.mkdir(mode=0o700)
        os.chown(directory, uid, gid)


def atomic_write(path: Path, text: str, mode: int, uid: int, gid: int) -> None:
    """Replace a file without leaving partial data or publicly readable credentials."""
    if path.is_symlink():
        raise ValueError(f"Refusing to replace a symlink: {path}")
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as stream:
            os.fchmod(stream.fileno(), mode)
            os.fchown(stream.fileno(), uid, gid)
            stream.write(text)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def update_config(
    path: Path,
    service: str | None = None,
    values: dict[str, Any] | None = None,
    *,
    uid: int | None = None,
    gid: int | None = None,
    cluster: str | None = None,
) -> None:
    """Initialize YAML or update one client section, preserving server policy."""
    uid = os.getuid() if uid is None else uid
    gid = os.getgid() if gid is None else gid
    if path.suffix not in (".yaml", ".yml"):
        raise ValueError("API configuration must be a .yaml or .yml file.")
    if service is None and path.exists():
        return
    # Only explicit initialization may create a configuration from the template.
    # Setup updates must fail if the user's configuration has disappeared.
    document = load_document(path) if service is not None or path.exists() else _defaults()
    if service is not None:
        _, services = cluster_settings(document, cluster)
        if service not in services:
            raise ValueError(f"Service {service!r} is not configured.")
        services[service].setdefault("client", {}).update(values or {})
    validate_document(document)
    ensure_directory(path.parent, uid, gid)
    atomic_write(path, yaml.safe_dump(document, sort_keys=False), 0o600, uid, gid)


def invoking_user() -> str:
    user = os.environ.get("SUDO_USER")
    if not user or user == "root":
        raise ValueError("Run setup with sudo from a regular account (SUDO_USER is required).")
    pwd.getpwnam(user)
    return user


def setup_configuration(
    *,
    cluster: str | None = None,
) -> tuple[dict[str, dict[str, Any]], Path, str]:
    """Select setup settings and runtime paths for the intended regular user."""
    username = invoking_user()
    owner_home = Path(pwd.getpwnam(username).pw_dir)
    selected = config_path(home=owner_home)
    settings = load_config(home=owner_home, cluster=cluster)
    return settings, selected, username
