"""Native slurmrestd client; requests and responses use the server's JSON schema.

No local model or version compatibility layer is maintained. Operations validate
their method/path against the deployed OpenAPI document before being sent.

This is a trusted internal backend adapter, not an authorization boundary. Native
mutation bodies and credentials must never be exposed directly to an agent or
remote request. Use api.operations for authenticated, scoped administration.
"""

from __future__ import annotations

import json
import math
import os
import pwd
import re
import subprocess
from dataclasses import dataclass, field
from http.client import HTTPException
from typing import Any, cast
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from hpc_pilot.api.config import expand_path, service_url

_VERSION = re.compile(r"v\d+\.\d+\.\d+")


class SlurmAPIError(RuntimeError):
    """An HTTP, transport, or Slurm application error."""

    def __init__(self, message: str, *, status: int = 0, code: str = "client_error"):
        super().__init__(message)
        self.status = status
        self.code = code
        # Set only after dispatching a mutation whose result cannot be verified.
        self.outcome_unknown = False


class SlurmConfigurationError(ValueError):
    """Invalid local client settings; no native operation has been sent."""

    code = "invalid_configuration"


def version_setting(value: str | None) -> str | None:
    """Blank/None inherits; 'auto' explicitly requests namespace discovery."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise SlurmConfigurationError("API version must be auto or have the form v0.0.XX.")
    value = value.strip()
    if value and value != "auto" and not _VERSION.fullmatch(value):
        raise SlurmConfigurationError("API version must be auto or have the form v0.0.XX.")
    return value or None


def _invalid_json_constant(value: str) -> None:
    raise ValueError("Non-finite JSON number.")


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
    ``api_version`` is a legacy fallback for both namespaces. Namespace-specific
    settings override it, including an explicit ``auto``. Discovery never changes
    these settings; each namespace is selected independently from cached OpenAPI.
    """

    base_url: str
    token: str = field(repr=False)
    username: str
    api_version: str | None = None
    timeout: float = 10.0
    max_response_bytes: int = 16 * 1024 * 1024
    scheduler_api_version: str | None = field(default=None, kw_only=True)
    accounting_api_version: str | None = field(default=None, kw_only=True)
    _schema: dict[str, Any] | None = field(default=None, init=False, repr=False)

    def __post_init__(self) -> None:
        try:
            self.base_url = service_url(self.base_url)
        except ValueError:
            raise SlurmConfigurationError("Invalid Slurm HTTP(S) service address.") from None
        if (
            not isinstance(self.token, str)
            or not isinstance(self.username, str)
            or not self.token
            or not self.username
        ):
            raise SlurmConfigurationError("A Slurm JWT and username are required.")
        if self.token == "daemon":
            raise SlurmConfigurationError(
                "SLURM_JWT=daemon is for the REST server only; "
                "obtain a user JWT with scontrol token."
            )
        if any(c in self.token + self.username for c in "\r\n"):
            raise SlurmConfigurationError("Credentials must not contain newlines.")
        self.api_version = version_setting(self.api_version)
        self.scheduler_api_version = version_setting(self.scheduler_api_version)
        self.accounting_api_version = version_setting(self.accounting_api_version)
        if (
            isinstance(self.timeout, bool)
            or not isinstance(self.timeout, (int, float))
            or not math.isfinite(self.timeout)
            or self.timeout <= 0
        ):
            raise SlurmConfigurationError("Timeout must be a positive, finite number.")
        if (
            isinstance(self.max_response_bytes, bool)
            or not isinstance(self.max_response_bytes, int)
            or self.max_response_bytes <= 0
        ):
            raise SlurmConfigurationError("Response limit must be a positive integer.")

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
                    raise SlurmAPIError(
                        "Slurm response exceeds the configured size limit.",
                        code="response_too_large",
                    )
                length = response.headers.get("Content-Length")
                if length is not None and int(length) != len(payload):
                    raise SlurmAPIError("Slurm response was truncated.", code="invalid_response")
                result = json.loads(payload, parse_constant=_invalid_json_constant)
        except HTTPError as exc:
            try:
                detail = self._http_error_detail(exc)
            finally:
                exc.close()
            hint = {
                401: "Check or refresh SLURM_JWT.",
                403: "Check the user's Slurm permissions.",
                404: "Check the service URL and supported API version.",
                500: "Check slurmrestd/controller/database logs; HTTP 500 alone is inconclusive.",
            }.get(exc.code, "Check slurmrestd or its proxy.")
            message = f"HTTP {exc.code}: {hint}"
            if detail:
                message += f" Slurm response: {detail}"
            code = {
                401: "authentication_failed",
                403: "permission_denied",
                404: "unsupported_operation"
                if path != "/openapi.json"
                else "discovery_unavailable",
                405: "unsupported_operation",
                502: "service_unavailable",
                503: "service_unavailable",
                504: "service_unavailable",
            }.get(exc.code, "http_error")
            raise SlurmAPIError(message, status=exc.code, code=code) from None
        except (URLError, OSError, HTTPException) as exc:
            detail = str(exc).replace(self.token, "[redacted]")
            raise SlurmAPIError(
                f"Unable to complete Slurm request: {detail}. "
                "For a mutation, verify server state before retrying.",
                code="service_unavailable",
            ) from None
        except (ValueError, UnicodeError, RecursionError):
            raise SlurmAPIError(
                "slurmrestd returned invalid JSON.", code="invalid_response"
            ) from None
        if not isinstance(result, dict):
            raise SlurmAPIError("Expected a JSON object from slurmrestd.", code="invalid_response")
        if result.get("errors"):
            detail = json.dumps(result["errors"]).replace(self.token, "[redacted]")[:2000]
            raise SlurmAPIError(f"Slurm reported errors: {detail}", code="slurm_error")
        return cast(dict[str, Any], result)

    def _http_error_detail(self, error: HTTPError) -> str:
        """Extract a bounded server diagnostic without exposing the user's token."""
        try:
            body = (
                error.read(min(8192, self.max_response_bytes))
                .decode("utf-8", errors="replace")
                .strip()
            )
        except (OSError, HTTPException):
            return ""
        try:
            data = json.loads(body)
        except (ValueError, RecursionError):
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
            # A failed refresh must not leave stale capabilities usable.
            self._schema = None
            schema = self._get("/openapi.json")
            paths = schema.get("paths")
            if not isinstance(paths, dict) or any(
                not isinstance(path, str)
                or not path.startswith("/")
                or any(c.isspace() or ord(c) < 32 for c in path)
                or "?" in path
                or "#" in path
                or not isinstance(methods, dict)
                or any(
                    method in ("get", "post", "put", "patch", "delete")
                    and not isinstance(operation, dict)
                    for method, operation in methods.items()
                )
                for path, methods in paths.items()
            ):
                raise SlurmAPIError(
                    "OpenAPI response has an invalid paths object.", code="invalid_response"
                )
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
        setting = "scheduler_api_version" if namespace == "slurm" else "accounting_api_version"
        selected = version_setting(getattr(self, setting)) or version_setting(self.api_version)
        if not versions:
            raise SlurmAPIError(
                f"No {namespace} namespace is advertised. Check the native OpenAPI plugin "
                "and service configuration; selecting a version cannot enable endpoints.",
                code="namespace_unavailable",
            )
        if selected in (None, "auto"):
            if len(versions) != 1:
                raise SlurmAPIError(
                    f"Expected one {namespace} API version; found {versions}. "
                    f"Set {setting} explicitly in configuration.",
                    code="version_ambiguous",
                )
            selected = versions[0]
        if selected not in versions:
            raise SlurmAPIError(
                f"{namespace}/{selected} is unavailable on this server; advertised: {versions}.",
                code="version_unavailable",
            )
        return selected

    def capabilities(self) -> dict[str, Any]:
        """Advertised operations, not a health check or authorization guarantee."""
        namespaces = {}
        paths = {}
        for namespace in ("slurm", "slurmdb"):
            versions = self.versions(namespace)
            selected = None
            error = None
            try:
                selected = self.select_version(namespace)
            except SlurmAPIError as exc:
                error = {"code": exc.code, "message": str(exc)}
            advertised = {
                path: [m.upper() for m in methods if m in ("get", "post", "put", "patch", "delete")]
                for path, methods in self.schema()["paths"].items()
                if any(path.startswith(f"/{namespace}/{v}/") for v in versions)
            }
            namespaces[namespace] = {
                "advertised": bool(versions),
                "versions": versions,
                "selected_version": selected,
                "selection_error": error,
                "health": "not_checked",
                "paths": advertised,
            }
            paths.update(
                {p: m for p, m in advertised.items() if p.startswith(f"/{namespace}/{selected}/")}
            )
        return {
            "api_version": namespaces["slurm"]["selected_version"],
            "scheduler_api_version": namespaces["slurm"]["selected_version"],
            "accounting_api_version": namespaces["slurmdb"]["selected_version"],
            "namespaces": namespaces,
            "paths": paths,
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
        try:
            return self._request(method, path, params=params, body=body)
        except SlurmAPIError as exc:
            if method != "GET" or endpoint in ("job/{id}/requeue", "reconfigure"):
                # Once dispatched, even a malformed response or server error can
                # follow a side effect. Never imply rollback or retry the request.
                exc.outcome_unknown = True
                exc.args = (
                    f"{exc} Mutation outcome unknown; verify server state before retrying.",
                )
            raise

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
