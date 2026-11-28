"""Native slurmrestd client; requests and responses use the server's JSON schema.

No local model or version compatibility layer is maintained. Operations validate
their method/path against the deployed OpenAPI document before being sent.
"""

from __future__ import annotations

import json
import math
import os
import pwd
import re
import subprocess
from dataclasses import dataclass, field
from typing import Any, cast
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from hpc_pilot.api.config import expand_path

_VERSION = re.compile(r"v\d+\.\d+\.\d+")


class SlurmAPIError(RuntimeError):
    """An HTTP, transport, or Slurm application error."""

    def __init__(self, message: str, *, status: int = 0, code: str = "client_error"):
        super().__init__(message)
        self.status = status
        self.code = code


def user_token(username: str, slurm_conf: str | None = None) -> str:
    """Issue a local user JWT; setup may run this as the invoking sudo user."""
    current = pwd.getpwuid(os.geteuid()).pw_name
    command = ["scontrol", "token"]
    if username != current:
        if os.geteuid() != 0:
            raise SlurmAPIError(
                "Automatic JWT issuance requires the current Linux user; "
                "provide SLURM_JWT for another account."
            )
        command = ["runuser", "-u", username, "--", *command]
    environment = dict(os.environ)
    environment.pop("SLURM_JWT", None)
    if slurm_conf is not None:
        environment["SLURM_CONF"] = str(expand_path(slurm_conf))
    try:
        result = subprocess.run(
            command, env=environment, capture_output=True, text=True, timeout=15, check=False
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise SlurmAPIError(
            "Unable to issue a local user JWT; check scontrol and the controller."
        ) from exc
    match = re.fullmatch(r"SLURM_JWT=(\S+)", result.stdout.strip())
    if result.returncode or not match or match[1] == "daemon":
        raise SlurmAPIError(
            "Slurm token issuance failed. Run setup_slurm on the controller "
            "and verify that local user token creation is allowed."
        )
    return match[1]


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(
        self, req: Request, fp: Any, code: int, msg: str, headers: Any, newurl: str
    ) -> None:
        # Do not forward authentication headers to a redirect destination.
        return None


@dataclass
class SlurmClient:
    """Connect to a configured Slurm REST service with JWT authentication.

    ``base_url`` is the service root, e.g. ``http://127.0.0.1:6820``.
    ``api_version`` is explicit because supported versions vary by server.
    """

    base_url: str
    token: str = field(repr=False)
    username: str
    api_version: str | None = None
    timeout: float = 10.0
    max_response_bytes: int = 16 * 1024 * 1024
    _schema: dict[str, Any] | None = field(default=None, init=False, repr=False)

    def __post_init__(self) -> None:
        url = urlsplit(self.base_url)
        if (
            url.scheme not in ("http", "https")
            or not url.hostname
            or url.username is not None
            or url.password is not None
            or url.query
            or url.fragment
        ):
            raise ValueError("URL must be an HTTP(S) service root without credentials or query.")
        self.base_url = self.base_url.rstrip("/")
        if not self.token or not self.username:
            raise ValueError("A Slurm JWT and username are required.")
        if self.token == "daemon":
            raise ValueError(
                "SLURM_JWT=daemon is for the REST server only; "
                "obtain a user JWT with scontrol token."
            )
        if any(c in self.token + self.username for c in "\r\n"):
            raise ValueError("Credentials must not contain newlines.")
        if self.api_version is not None and not _VERSION.fullmatch(self.api_version):
            raise ValueError("API version must have the form v0.0.XX.")
        if not math.isfinite(self.timeout) or self.timeout <= 0:
            raise ValueError("Timeout must be a positive, finite number.")
        if self.max_response_bytes <= 0:
            raise ValueError("Response limit must be positive.")

    def _get(self, path: str) -> dict[str, Any]:
        return self._request("GET", path)

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Send once; even some native GET operations have side effects."""
        headers = {
            "Accept": "application/json",
            "X-SLURM-USER-NAME": self.username,
            "X-SLURM-USER-TOKEN": self.token,
        }
        data = None
        if body is not None:
            if not isinstance(body, dict):
                raise ValueError("Slurm request bodies must be JSON objects.")
            data = json.dumps(body, allow_nan=False).encode()
            headers["Content-Type"] = "application/json"
        query = urlencode({k: v for k, v in (params or {}).items() if v is not None}, doseq=True)
        request = Request(
            self.base_url + path + ("?" + query if query else ""),
            headers=headers,
            data=data,
            method=method,
        )
        opener = build_opener(ProxyHandler({}), _NoRedirect())
        try:
            with opener.open(request, timeout=self.timeout) as response:
                payload = response.read(self.max_response_bytes + 1)
                if len(payload) > self.max_response_bytes:
                    raise SlurmAPIError("Slurm response exceeds the configured size limit.")
                result = json.loads(payload) if payload else {}
        except HTTPError as exc:
            try:
                detail = self._http_error_detail(exc)
            finally:
                exc.close()
            hint = {
                401: "Check or refresh SLURM_JWT.",
                403: "Check the user's Slurm permissions.",
                404: "Check the service URL and supported API version.",
                500: (
                    "Refresh the user JWT, verify SLURM_USER, and check slurmrestd/controller logs."
                ),
            }.get(exc.code, "Check slurmrestd or its proxy.")
            message = f"HTTP {exc.code}: {hint}"
            if detail:
                message += f" Slurm response: {detail}"
            raise SlurmAPIError(message, status=exc.code, code="http_error") from None
        except (URLError, OSError) as exc:
            detail = str(exc).replace(self.token, "[redacted]")
            raise SlurmAPIError(
                f"Unable to complete Slurm request: {detail}. "
                "For a mutation, verify server state before retrying.",
                code="transport_error",
            ) from None
        except (ValueError, UnicodeError):
            raise SlurmAPIError("slurmrestd returned invalid JSON.") from None
        if not isinstance(result, dict):
            raise SlurmAPIError("Expected a JSON object from slurmrestd.")
        if result.get("errors"):
            detail = json.dumps(result["errors"]).replace(self.token, "[redacted]")[:2000]
            raise SlurmAPIError(f"Slurm reported errors: {detail}", code="slurm_error")
        return cast(dict[str, Any], result)

    def _http_error_detail(self, error: HTTPError) -> str:
        """Extract a bounded server diagnostic without exposing the user's token."""
        try:
            body = error.read(8192).decode("utf-8", errors="replace").strip()
        except OSError:
            return ""
        try:
            data = json.loads(body)
        except ValueError:
            # Plain authentication failures are useful; proxy HTML pages are not.
            detail = body if error.headers.get_content_type() == "text/plain" else ""
        else:
            detail = ""
            if isinstance(data, dict):
                for key in ("errors", "error", "message", "detail"):
                    if data.get(key):
                        value = data[key]
                        detail = value if isinstance(value, str) else json.dumps(value)
                        break
        return " ".join(detail.replace(self.token, "[redacted]").split())[:2000]

    def schema(self, *, refresh: bool = False) -> dict[str, Any]:
        """Return native OpenAPI, cached for this client instance."""
        if self._schema is None or refresh:
            schema = self._get("/openapi.json")
            if not isinstance(schema.get("paths"), dict):
                raise SlurmAPIError("OpenAPI response has no paths object.")
            self._schema = schema
        return self._schema

    def versions(self, namespace: str = "slurm") -> list[str]:
        """List advertised versions for the scheduler or accounting namespace."""
        if namespace not in ("slurm", "slurmdb"):
            raise ValueError("Namespace must be slurm or slurmdb.")
        versions = {
            match.group(1)
            for path in self.schema()["paths"]
            if (match := re.match(rf"^/{namespace}/(v\d+\.\d+\.\d+)/", path))
        }
        return sorted(versions, key=lambda v: tuple(int(n) for n in v[1:].split(".")))

    def select_version(self, namespace: str = "slurm") -> str:
        versions = self.versions(namespace)
        if self.api_version is None:
            if len(versions) != 1:
                raise SlurmAPIError(
                    f"Expected one {namespace} API version; found {versions}. "
                    "Set api_version explicitly in configuration.",
                    code="version_unavailable",
                )
            self.api_version = versions[0]
        if self.api_version not in versions:
            raise SlurmAPIError(
                f"{namespace}/{self.api_version} is unavailable on this server.",
                code="version_unavailable",
            )
        return self.api_version

    def capabilities(self) -> dict[str, Any]:
        version = self.select_version()
        return {
            "api_version": version,
            "paths": {
                path: [m.upper() for m in methods if m in ("get", "post", "put", "patch", "delete")]
                for path, methods in self.schema()["paths"].items()
                if path.startswith((f"/slurm/{version}/", f"/slurmdb/{version}/"))
                and isinstance(methods, dict)
            },
        }

    def _operation(
        self,
        namespace: str,
        method: str,
        endpoint: str,
        *,
        identifier: str | None = None,
        params: dict[str, Any] | None = None,
        body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if identifier is not None and (
            not identifier
            or identifier in (".", "..")
            or "/" in identifier
            or any(ord(c) < 32 for c in identifier)
        ):
            raise ValueError("Invalid resource identifier.")
        version = self.select_version(namespace)
        template = f"/{namespace}/{version}/{endpoint}".rstrip("/")
        # Parameter names and trailing slashes come from the actual server schema.
        matches = [
            path
            for path, methods in self.schema()["paths"].items()
            if re.sub(r"\{[^}]+\}", "{id}", path).rstrip("/") == template
            and isinstance(methods, dict)
            and method.lower() in methods
        ]
        if len(matches) != 1:
            raise SlurmAPIError(
                f"Server does not advertise an unambiguous {method} {template} operation.",
                code="unsupported_operation",
            )
        path = matches[0]
        if identifier is not None:
            path = re.sub(r"\{[^}]+\}", lambda _: quote(identifier, safe=""), path)
        return self._request(method, path, params=params, body=body)

    def query(
        self,
        resource: str,
        identifier: str | None = None,
        **filters: Any,
    ) -> dict[str, Any]:
        """Read scheduler data; filters and responses retain native Slurm fields."""
        resources = {
            "nodes": "node",
            "jobs": "job",
            "partitions": "partition",
            "reservations": "reservation",
        }
        if resource not in resources and resource not in ("ping", "diag", "shares", "conf"):
            raise ValueError("Unsupported Slurm query.")
        if identifier is not None and resource not in resources:
            raise ValueError("This query does not accept an identifier.")
        endpoint = f"{resources[resource]}/{{id}}" if identifier is not None else resource
        return self._operation("slurm", "GET", endpoint, identifier=identifier, params=filters)

    def accounting_query(
        self,
        resource: str,
        identifier: str | None = None,
        **filters: Any,
    ) -> dict[str, Any]:
        resources = {
            "jobs": "job",
            "accounts": "account",
            "associations": "association",
            "qos": "qos",
            "users": "user",
            "clusters": "cluster",
        }
        if resource not in resources and resource not in ("ping", "tres", "diag", "conf", "config"):
            raise ValueError("Unsupported Slurm accounting query.")
        if identifier is not None and resource not in (
            "jobs",
            "accounts",
            "qos",
            "users",
            "clusters",
        ):
            raise ValueError("Use native query filters for this accounting resource.")
        endpoint = f"{resources[resource]}/{{id}}" if identifier is not None else resource
        return self._operation("slurmdb", "GET", endpoint, identifier=identifier, params=filters)

    def update_node(self, name: str, body: dict[str, Any]) -> dict[str, Any]:
        return self._operation("slurm", "POST", "node/{id}", identifier=name, body=body)

    def update_job(self, job_id: str, body: dict[str, Any]) -> dict[str, Any]:
        """Native job update, including hold/release fields supported by this server."""
        return self._operation("slurm", "POST", "job/{id}", identifier=job_id, body=body)

    def cancel_job(self, job_id: str, **filters: Any) -> dict[str, Any]:
        return self._operation("slurm", "DELETE", "job/{id}", identifier=job_id, params=filters)

    def submit_job(self, body: dict[str, Any]) -> dict[str, Any]:
        return self._operation("slurm", "POST", "job/submit", body=body)

    def requeue_job(self, job_id: str) -> dict[str, Any]:
        # Slurm exposes this mutation as GET; it must never be automatically retried.
        return self._operation("slurm", "GET", "job/{id}/requeue", identifier=job_id)

    def update_partitions(self, body: dict[str, Any]) -> dict[str, Any]:
        return self._operation("slurm", "POST", "partitions", body=body)

    def create_reservation(self, body: dict[str, Any]) -> dict[str, Any]:
        return self._operation("slurm", "POST", "reservation", body=body)

    def update_reservations(self, body: dict[str, Any]) -> dict[str, Any]:
        return self._operation("slurm", "POST", "reservations", body=body)

    def delete_reservation(self, name: str) -> dict[str, Any]:
        return self._operation("slurm", "DELETE", "reservation/{id}", identifier=name)

    def reconfigure(self) -> dict[str, Any]:
        return self._operation("slurm", "GET", "reconfigure")

    def update_accounts(self, body: dict[str, Any]) -> dict[str, Any]:
        """Create/update accounts using the native accounting request envelope."""
        return self._operation("slurmdb", "POST", "accounts", body=body)

    def update_associations(self, body: dict[str, Any]) -> dict[str, Any]:
        return self._operation("slurmdb", "POST", "associations", body=body)

    def update_users(self, body: dict[str, Any]) -> dict[str, Any]:
        return self._operation("slurmdb", "POST", "users", body=body)

    def update_qos(self, body: dict[str, Any]) -> dict[str, Any]:
        return self._operation("slurmdb", "POST", "qos", body=body)
