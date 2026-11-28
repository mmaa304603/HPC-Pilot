"""Native Warewulf REST client using HTTP Basic authentication.

Extended operations use the deployed OpenAPI document, not a version matrix.
Request fields and responses retain Warewulf's native JSON format.
"""

from __future__ import annotations

import base64
import json
import math
import os
import re
import shlex
import stat
from dataclasses import dataclass, field
from http.client import HTTPException
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


class WarewulfAPIError(RuntimeError):
    """A Warewulf HTTP or response error."""

    def __init__(self, message: str, *, status: int = 0, code: str = "client_error"):
        super().__init__(message)
        self.status = status
        self.code = code


def read_credentials(path: Path) -> dict[str, str]:
    """Read the private Warewulf credentials without executing shell code."""
    if path.is_symlink():
        raise ValueError(f"Credentials must not be a symlink: {path}")
    metadata = path.stat()
    if stat.S_IMODE(metadata.st_mode) & 0o077:
        raise ValueError(f"Credentials must be a private file (chmod 600): {path}")
    if os.geteuid() != 0 and metadata.st_uid not in (os.geteuid(), 0):
        raise ValueError(f"Credentials file belongs to a different user: {path}")
    result = {}
    for line in path.read_text().splitlines():
        words = shlex.split(line)
        if len(words) == 2 and words[0] == "export" and "=" in words[1]:
            key, value = words[1].split("=", 1)
            result[key] = value
    return result


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(
        self, req: Request, fp: Any, code: int, msg: str, headers: Any, newurl: str
    ) -> None:
        return None


@dataclass
class WarewulfClient:
    """Use a configured Warewulf management API without invoking wwctl.

    Mutations execute immediately. Callers own approvals and must verify server
    state after an interrupted request before retrying it.
    """

    base_url: str
    username: str
    password: str = field(repr=False)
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
        if not self.username or not self.password or ":" in self.username:
            raise ValueError("A Warewulf API username (without ':') and password are required.")
        if not math.isfinite(self.timeout) or self.timeout <= 0:
            raise ValueError("Timeout must be a positive, finite number.")
        if self.max_response_bytes <= 0:
            raise ValueError("Response limit must be positive.")
        self.base_url = self.base_url.rstrip("/")

    def query(self, resource: str, identifier: str | None = None) -> Any:
        """List nodes, profiles, images, or overlays, or inspect one by name."""
        if resource not in ("nodes", "profiles", "images", "overlays"):
            raise ValueError("Unsupported Warewulf query.")
        if identifier is None:
            path = f"/api/{resource}" + ("" if resource == "images" else "/")
        else:
            self._identifier(identifier)
            path = f"/api/{resource}/{quote(identifier, safe='')}"
        # Keep the original reads usable without requiring schema discovery.
        return self._request("GET", path)

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        body: dict[str, Any] | None = None,
        create_only: bool = False,
    ) -> Any:
        credentials = base64.b64encode(f"{self.username}:{self.password}".encode()).decode()
        secrets = [credentials, self.password]
        headers = {"Accept": "application/json", "Authorization": f"Basic {credentials}"}
        data = None
        if body is not None:
            if not isinstance(body, dict):
                raise ValueError("Warewulf request bodies must be JSON objects.")
            data = json.dumps(body, allow_nan=False).encode()
            headers["Content-Type"] = "application/json"
            # Image imports may carry a second credential for the OCI registry.
            if isinstance(body.get("password"), str) and body["password"]:
                secrets.append(body["password"])
        if create_only:
            headers["If-None-Match"] = "*"
        query = urlencode(
            {
                k: str(v).lower() if isinstance(v, bool) else v
                for k, v in (params or {}).items()
                if v is not None
            }
        )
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
                    raise WarewulfAPIError("Warewulf response exceeds the configured size limit.")
                # Native overlay builds return arrays or strings; deletes may be empty.
                return json.loads(payload) if payload else None
        except HTTPError as exc:
            try:
                detail = self._error_detail(exc, secrets)
            finally:
                exc.close()
            hint = {
                401: "Check WAREWULF_API_USER and WAREWULF_API_PASSWORD.",
                403: "Check api:allowed subnets; connect from localhost or an SSH tunnel.",
                404: "Check that the API is enabled and the resource exists.",
            }.get(exc.code, "Check warewulfd logs.")
            message = f"HTTP {exc.code}: {hint}"
            if detail:
                message += f" Warewulf response: {detail}"
            raise WarewulfAPIError(message, status=exc.code, code="http_error") from None
        except (URLError, OSError, HTTPException):
            raise WarewulfAPIError(
                "Unable to complete Warewulf request. Check the listener and connection. "
                "For a mutation, verify server state before retrying.",
                code="transport_error",
            ) from None
        except (ValueError, UnicodeError):
            raise WarewulfAPIError("Warewulf returned invalid JSON.") from None

    @staticmethod
    def _error_detail(error: HTTPError, secrets: list[str]) -> str:
        try:
            payload = error.read(8193)
            # Do not print a truncated credential from a partial error document.
            if len(payload) > 8192:
                return ""
            result = json.loads(payload)
        except (OSError, HTTPException, ValueError, UnicodeError):
            return ""
        if not isinstance(result, dict):
            return ""
        detail = result.get("error", result.get("message", result.get("detail", "")))
        if not isinstance(detail, str):
            detail = json.dumps(detail)
        # Structured diagnostics can include JSON-escaped credentials as well.
        redactions = {value for secret in secrets for value in (secret, json.dumps(secret)[1:-1])}
        for secret in sorted(redactions, key=len, reverse=True):
            detail = detail.replace(secret, "[redacted]")
        return " ".join(detail.split())[:2000]

    def schema(self, *, refresh: bool = False) -> dict[str, Any]:
        """Return native OpenAPI, cached per client; refresh after server changes."""
        if self._schema is None or refresh:
            schema = self._request("GET", "/api/docs/openapi.json")
            if not isinstance(schema, dict) or not isinstance(schema.get("paths"), dict):
                raise WarewulfAPIError("OpenAPI response has no paths object.")
            self._schema = schema
        return self._schema

    def capabilities(self) -> dict[str, Any]:
        """Report advertised native paths/methods; inspect schema() for fields."""
        return {
            "paths": {
                path: [m.upper() for m in methods if m in ("get", "post", "put", "patch", "delete")]
                for path, methods in self.schema()["paths"].items()
                if path.startswith("/api/") and isinstance(methods, dict)
            }
        }

    @staticmethod
    def _identifier(identifier: str) -> None:
        if (
            not isinstance(identifier, str)
            or not identifier
            or identifier in (".", "..")
            or any(c in identifier for c in "/\\%")
            or any(ord(c) < 32 or ord(c) == 127 for c in identifier)
        ):
            raise ValueError("Invalid resource identifier.")

    @staticmethod
    def _file_path(path: str) -> str:
        # Warewulf handlers unescape the already decoded query once more. Reject
        # ambiguous encodings rather than risk reading/writing a different file.
        if (
            not isinstance(path, str)
            or not path
            or not path.strip("/")
            or any(part in (".", "..") for part in path.split("/"))
            or any(c in path for c in "\\%+")
            or any(ord(c) < 32 or ord(c) == 127 for c in path)
        ):
            raise ValueError("Invalid overlay file path (no traversal, backslash, '%' or '+').")
        return path

    def _parameter(self, parameter: dict[str, Any]) -> dict[str, Any]:
        """Resolve a local OpenAPI parameter reference, without fetching URLs."""
        ref = parameter.get("$ref")
        if not isinstance(ref, str) or not ref.startswith("#/components/parameters/"):
            return parameter
        name = ref.removeprefix("#/components/parameters/").replace("~1", "/").replace("~0", "~")
        resolved = self.schema().get("components", {}).get("parameters", {}).get(name, {})
        return resolved if isinstance(resolved, dict) else {}

    def _operation(
        self,
        method: str,
        endpoint: str,
        *,
        identifier: str | None = None,
        params: dict[str, Any] | None = None,
        body: dict[str, Any] | None = None,
        create_only: bool = False,
    ) -> Any:
        if "{}" in endpoint and identifier is None:
            raise ValueError("A resource identifier is required.")
        if identifier is not None:
            self._identifier(identifier)
        template = f"/api/{endpoint}".rstrip("/")
        matches = [
            (path, item)
            for path, item in self.schema()["paths"].items()
            if re.sub(r"\{[^}]+\}", "{}", path.rstrip("/")) == template
            and isinstance(item, dict)
            and isinstance(item.get(method.lower()), dict)
        ]
        if len(matches) != 1:
            raise WarewulfAPIError(
                f"The server does not advertise {method} {template} unambiguously.",
                code="unsupported_operation",
            )
        path, item = matches[0]
        if create_only:
            parameters = item.get("parameters", []) + item[method.lower()].get("parameters", [])
            if not any(
                p.get("in") == "header" and p.get("name", "").lower() == "if-none-match"
                for raw in parameters
                if isinstance(raw, dict)
                for p in [self._parameter(raw)]
            ):
                raise WarewulfAPIError(
                    "This endpoint does not advertise If-None-Match; create-only is unavailable.",
                    code="unsupported_feature",
                )
        if identifier is not None:
            path = re.sub(r"\{[^}]+\}", lambda _: quote(identifier, safe=""), path)
        return self._request(method, path, params=params, body=body, create_only=create_only)

    def node_raw(self, identifier: str) -> Any:
        """Read a node without inherited profile values."""
        return self._operation("GET", "nodes/{}/raw", identifier=identifier)

    def node_fields(self, identifier: str) -> Any:
        """Read field values and their originating profiles."""
        return self._operation("GET", "nodes/{}/fields", identifier=identifier)

    def node_overlays(self, identifier: str) -> Any:
        """Read built system/runtime overlay information for a node."""
        return self._operation("GET", "nodes/{}/overlays", identifier=identifier)

    def create_node(
        self, identifier: str, body: dict[str, Any], *, create_only: bool = True
    ) -> Any:
        """PUT native {\"node\": {...}}. create_only=False permits replacement."""
        return self._operation(
            "PUT",
            "nodes/{}",
            identifier=identifier,
            body=body,
            create_only=create_only,
        )

    def update_node(self, identifier: str, body: dict[str, Any]) -> Any:
        """PATCH native {\"node\": {...}} using Warewulf's merge semantics."""
        return self._operation("PATCH", "nodes/{}", identifier=identifier, body=body)

    def delete_node(self, identifier: str) -> Any:
        return self._operation("DELETE", "nodes/{}", identifier=identifier)

    def create_profile(
        self, identifier: str, body: dict[str, Any], *, create_only: bool = True
    ) -> Any:
        """PUT native {\"profile\": {...}}. create_only=False permits replacement."""
        return self._operation(
            "PUT",
            "profiles/{}",
            identifier=identifier,
            body=body,
            create_only=create_only,
        )

    def update_profile(self, identifier: str, body: dict[str, Any]) -> Any:
        """PATCH native {\"profile\": {...}} using Warewulf's merge semantics."""
        return self._operation("PATCH", "profiles/{}", identifier=identifier, body=body)

    def delete_profile(self, identifier: str) -> Any:
        return self._operation("DELETE", "profiles/{}", identifier=identifier)

    def import_image(self, identifier: str, body: dict[str, Any]) -> Any:
        """Import with native uri/nohttps/user/password fields; runs synchronously."""
        return self._operation("POST", "images/{}/import", identifier=identifier, body=body)

    def rename_image(self, identifier: str, name: str, *, build: bool = True) -> Any:
        self._identifier(name)
        return self._operation(
            "PATCH",
            "images/{}",
            identifier=identifier,
            body={"name": name},
            params={"build": build},
        )

    def build_image(self, identifier: str, *, force: bool = False) -> Any:
        """Build synchronously; configure a timeout appropriate to image size."""
        return self._operation(
            "POST",
            "images/{}/build",
            identifier=identifier,
            params={"force": force},
        )

    def delete_image(self, identifier: str) -> Any:
        return self._operation("DELETE", "images/{}", identifier=identifier)

    def create_overlay(self, identifier: str) -> Any:
        """Create a site overlay using native PUT semantics."""
        return self._operation("PUT", "overlays/{}", identifier=identifier)

    def delete_overlay(self, identifier: str, *, force: bool = False) -> Any:
        return self._operation(
            "DELETE",
            "overlays/{}",
            identifier=identifier,
            params={"force": force},
        )

    def overlay_file(self, identifier: str, path: str, *, render: str | None = None) -> Any:
        """Read native contents/metadata, optionally rendering for a node."""
        if render is not None:
            self._identifier(render)
        return self._operation(
            "GET",
            "overlays/{}/file",
            identifier=identifier,
            params={"path": self._file_path(path), "render": render},
        )

    def write_overlay_file(
        self,
        identifier: str,
        path: str,
        content: str,
        *,
        create_only: bool = True,
    ) -> Any:
        """Write text; set create_only=False explicitly to overwrite an existing file."""
        if not isinstance(content, str):
            raise ValueError("Overlay file content must be text.")
        return self._operation(
            "PUT",
            "overlays/{}/file",
            identifier=identifier,
            params={"path": self._file_path(path)},
            body={"content": content},
            create_only=create_only,
        )

    def delete_overlay_file(
        self,
        identifier: str,
        path: str,
        *,
        force: bool = False,
        cleanup: bool = False,
    ) -> Any:
        return self._operation(
            "DELETE",
            "overlays/{}/file",
            identifier=identifier,
            params={"path": self._file_path(path), "force": force, "cleanup": cleanup},
        )

    def build_overlays(self, identifier: str | None = None) -> Any:
        """Build one node's overlays, or all nodes' overlays when omitted."""
        endpoint = "nodes/overlays/build" if identifier is None else "nodes/{}/overlays/build"
        return self._operation("POST", endpoint, identifier=identifier)
