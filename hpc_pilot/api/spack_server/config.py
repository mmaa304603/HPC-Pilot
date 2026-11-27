"""Administrator-owned host configuration, loaded once for each service lifetime."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from hpc_pilot.api.spack_server.models import NAME


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Profile(StrictModel):
    description: str = Field(default="", max_length=300)
    allowed_roots: list[str] = Field(min_length=1)
    # Each root must satisfy its corresponding constraint after concretization.
    constraints: dict[str, str] = Field(default_factory=dict)
    targets: list[str] = Field(min_length=1)
    # Explicit site snapshot. No include paths, client configuration, or remote repos.
    packages: dict = Field(default_factory=dict)
    compilers: list[dict] = Field(default_factory=list)
    repositories: list[Path] = Field(min_length=1)
    upstreams: dict = Field(default_factory=dict)
    modules: dict = Field(default_factory=dict)
    reuse: bool = False
    revision: str = ""  # computed by load_settings, never supplied by a caller

    @field_validator("allowed_roots", "targets")
    @classmethod
    def names(cls, values):
        import re

        if any(not re.fullmatch(NAME, value) for value in values):
            raise ValueError("Invalid profile package or target name.")
        return values

    @model_validator(mode="after")
    def constraints_match_roots(self):
        if set(self.constraints) - set(self.allowed_roots):
            raise ValueError("Constraints must refer to allowed roots.")
        return self

    def public(self, profile_id):
        return {
            "profile_id": profile_id,
            "revision": self.revision,
            "description": self.description,
            "allowed_roots": self.allowed_roots,
            "targets": self.targets,
            "constraints": self.constraints,
        }


class Principal(StrictModel):
    name: str = Field(pattern="^" + NAME + "$")
    token_sha256: str = Field(pattern=r"^[a-f0-9]{64}$", repr=False)
    profiles: list[str] = Field(min_length=1)
    role: Literal["viewer", "operator"] = "viewer"
    expires_at: float = Field(gt=0, allow_inf_nan=False)
    artifacts: bool = False


class Settings(StrictModel):
    executable: Path
    spack_python: Path = Path("/usr/bin/python3")
    spack_version: Literal["0.23.1"] = "0.23.1"
    state_dir: Path
    store: Path
    bootstrap_root: Path
    # Trusted executable search path; credentials and caller environment are discarded.
    executable_path: str = "/usr/bin:/bin"
    profiles: dict[str, Profile]
    principals: list[Principal] = Field(min_length=1)
    concurrency: int = Field(default=2, ge=1, le=8)
    queue_limit: int = Field(default=16, ge=1, le=1000)
    per_user_limit: int = Field(default=2, ge=1, le=16)
    timeout_seconds: int = Field(default=120, ge=1, le=3600)
    memory_mb: int = Field(default=2048, ge=128, le=65536)
    workspace_mb: int = Field(default=128, ge=1, le=4096)
    output_bytes: int = Field(default=4 * 1024 * 1024, ge=1024, le=16 * 1024 * 1024)
    retention_seconds: int = Field(default=86400, ge=60, le=604800)
    max_operations: int = Field(default=1000, ge=1, le=100000)

    @model_validator(mode="after")
    def validate_paths(self):
        import re

        for path in (
            self.executable,
            self.spack_python,
            self.state_dir,
            self.store,
            self.bootstrap_root,
        ):
            if not path.is_absolute():
                raise ValueError("Host paths must be absolute.")
        for path in (self.store, self.bootstrap_root, self.executable.parent.parent):
            if (
                self.state_dir == path
                or self.state_dir in path.parents
                or path in self.state_dir.parents
            ):
                raise ValueError(
                    "State must be separate from Spack, bootstrap, and production store."
                )
        if not self.profiles or any(not re.fullmatch(NAME, key) for key in self.profiles):
            raise ValueError("Named profiles are required.")
        if len({p.name for p in self.principals}) != len(self.principals):
            raise ValueError("Principal names must be unique.")
        if len({p.token_sha256 for p in self.principals}) != len(self.principals):
            raise ValueError("Each principal needs a distinct token.")
        for principal in self.principals:
            if set(principal.profiles) - set(self.profiles):
                raise ValueError("Unknown principal profile.")
        return self


def tree_digest(root: Path) -> str:
    """Fingerprint administrator-maintained recipes/config; reject symlinked content."""
    digest = hashlib.sha256()
    if not root.is_dir() or root.is_symlink():
        raise ValueError("Approved repository/configuration directory is unavailable.")
    for path in sorted(root.rglob("*")):
        if ".git" in path.parts or "__pycache__" in path.parts or path.suffix == ".pyc":
            continue
        if path.is_symlink():
            raise ValueError("Approved repositories/configuration must not contain symlinks.")
        if path.is_file():
            digest.update(str(path.relative_to(root)).encode())
            with path.open("rb") as stream:
                for block in iter(lambda: stream.read(65536), b""):
                    digest.update(block)
    return digest.hexdigest()


def load_settings(path: Path) -> Settings:
    import yaml

    settings = Settings.model_validate(yaml.safe_load(path.read_text()))
    repo_digests = {}
    site = settings.executable.parent.parent / "etc" / "spack"
    site_digest = tree_digest(site)
    for profile in settings.profiles.values():
        for repo in profile.repositories:
            if not repo.is_absolute() or not (repo / "repo.yaml").is_file():
                raise ValueError("Each approved repository needs an absolute path and repo.yaml.")
            if settings.state_dir == repo or settings.state_dir in repo.parents:
                raise ValueError("Repositories must be outside writable service state.")
            if repo not in repo_digests:
                repo_digests[repo] = tree_digest(repo)
        snapshot = {
            "profile": profile.model_dump(mode="json", exclude={"revision"}),
            "repos": {str(repo): repo_digests[repo] for repo in profile.repositories},
            "site": site_digest,
            "spack_version": settings.spack_version,
        }
        profile.revision = hashlib.sha256(json.dumps(snapshot, sort_keys=True).encode()).hexdigest()
    return settings
