"""Spack gateway client; independent of FastAPI, Spack, and the agent runtime."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import tempfile
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from hpc_pilot.api.config import default_credentials_path, service_url
from hpc_pilot.api.warewulf import read_credentials


class SpackAPIError(RuntimeError):
    """Safe HTTP, transport, protocol, or operation error."""

    def __init__(self, message: str, *, status: int = 0, code: str = "client_error"):
        super().__init__(message)
        self.status = status
        self.code = code


def access_token() -> str:
    token = os.environ.get("SPACK_API_TOKEN", "")
    path = default_credentials_path("spack")
    if not token and path.exists():
        token = read_credentials(path).get("SPACK_API_TOKEN", "")
    if not token:
        raise SpackAPIError("Provide SPACK_API_TOKEN or a private spack.env credential file.")
    return token


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


@dataclass
class SpackClient:
    base_url: str
    token: str = field(repr=False)
    timeout: float = 10.0
    max_response_bytes: int = 16 * 1024 * 1024

    def __post_init__(self):
        self.base_url = service_url(self.base_url)
        url = urlsplit(self.base_url)
        if url.scheme == "http" and url.hostname not in ("localhost", "127.0.0.1", "::1"):
            raise ValueError("Spack credentials require HTTPS or a localhost SSH tunnel.")
        if not self.token or any(ord(c) < 33 or ord(c) > 126 for c in self.token):
            raise ValueError("A nonempty ASCII Spack token without whitespace is required.")
        if not math.isfinite(self.timeout) or self.timeout <= 0:
            raise ValueError("Timeout must be positive and finite.")
        if self.max_response_bytes <= 0:
            raise ValueError("Response limit must be positive.")

    def _request(self, method, path, *, params=None, body=None, key=None, raw=False):
        headers = {"Authorization": f"Bearer {self.token}", "Accept": "application/json"}
        if key:
            if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", key):
                raise ValueError("Invalid idempotency key.")
            headers["Idempotency-Key"] = key
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        query = urlencode({k: v for k, v in (params or {}).items() if v is not None})
        request = Request(
            self.base_url + "/v1/spack" + path + ("?" + query if query else ""),
            data=data,
            headers=headers,
            method=method,
        )
        # Never send tunnel credentials through environment-configured HTTP proxies.
        opener = build_opener(ProxyHandler({}), _NoRedirect())
        try:
            with opener.open(request, timeout=self.timeout) as response:
                payload = response.read(self.max_response_bytes + 1)
                digest = response.headers.get("X-Artifact-SHA256", "")
        except HTTPError as exc:
            code = "http_error"
            request_id = ""
            try:
                error = json.loads(exc.read(8192)).get("error", {})
                candidate = error.get("code", "")
                if re.fullmatch(r"[a-z_]{1,64}", candidate):
                    code = candidate
                candidate = error.get("request_id", "")
                if re.fullmatch(r"[a-f0-9]{32}", candidate):
                    request_id = candidate
            except (ValueError, AttributeError, TypeError):
                pass
            finally:
                exc.close()
            raise SpackAPIError(
                f"Spack HTTP {exc.code}: {code} (request {request_id or 'unknown'}).",
                status=exc.code,
                code=code,
            ) from None
        except (URLError, OSError):
            raise SpackAPIError(
                "Unable to reach the Spack gateway; check the URL and tunnel."
            ) from None
        if len(payload) > self.max_response_bytes:
            raise SpackAPIError("Spack response exceeds the configured size limit.")
        if raw:
            if (
                not re.fullmatch(r"[a-f0-9]{64}", digest)
                or hashlib.sha256(payload).hexdigest() != digest
            ):
                raise SpackAPIError("Artifact checksum verification failed.")
            return payload, digest
        try:
            result = json.loads(payload)
        except (ValueError, UnicodeError):
            raise SpackAPIError("Spack returned invalid JSON.") from None
        if not isinstance(result, dict):
            raise SpackAPIError("Spack returned an invalid response envelope.")
        return result

    def query(self, resource: str, *, profile_id=None, **filters) -> dict[str, Any]:
        allowed = {
            "health",
            "capabilities",
            "profiles",
            "architectures",
            "compilers",
            "providers",
            "packages",
            "installations",
            "modules",
            "configuration-summary",
        }
        if resource not in allowed:
            raise ValueError("Unsupported Spack query.")
        return self._request("GET", "/" + resource, params={"profile_id": profile_id, **filters})

    def inspect_package(self, name: str, profile_id: str):
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", name):
            raise ValueError("Invalid package name.")
        return self._request(
            "GET", "/packages/" + quote(name, safe=""), params={"profile_id": profile_id}
        )

    def concretize(
        self,
        root_specs,
        profile_id,
        *,
        unify="when_possible",
        reuse="site_default",
        idempotency_key=None,
    ):
        return self._request(
            "POST",
            "/concretizations",
            body={
                "root_specs": root_specs,
                "profile_id": profile_id,
                "unify": unify,
                "reuse": reuse,
            },
            key=idempotency_key or uuid.uuid4().hex,
        )

    @staticmethod
    def _operation_path(operation_id):
        if not re.fullmatch(r"[a-f0-9]{32}", operation_id):
            raise ValueError("Invalid operation ID.")
        return "/operations/" + operation_id

    def operation(self, operation_id):
        return self._request("GET", self._operation_path(operation_id))

    def result(self, operation_id):
        return self._request("GET", self._operation_path(operation_id) + "/result")

    def cancel(self, operation_id):
        return self._request("DELETE", self._operation_path(operation_id))

    def wait(self, operation_id, *, deadline=300.0, interval=1.0):
        if not all(math.isfinite(v) and v > 0 for v in (deadline, interval)):
            raise ValueError("Polling deadline and interval must be positive and finite.")
        end = time.monotonic() + deadline
        while True:
            result = self.operation(operation_id)
            if result["status"] not in ("queued", "running"):
                return result
            remaining = end - time.monotonic()
            if remaining <= 0:
                raise SpackAPIError(
                    "Polling deadline exceeded; the operation may still be running."
                )
            time.sleep(min(interval, remaining))

    def download(self, operation_id, kind, destination):
        if kind not in ("manifest", "lockfile", "diagnostics"):
            raise ValueError("Unsupported artifact kind.")
        payload, digest = self._request(
            "GET", self._operation_path(operation_id) + "/artifacts/" + kind, raw=True
        )
        path = Path(destination)
        if path.exists() or path.is_symlink():
            raise ValueError("Artifact destination already exists.")
        fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=".spack-artifact-")
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(payload)
            # Atomic publication without overwriting a concurrently created file.
            os.link(temporary, path)
        finally:
            os.unlink(temporary)
        return {"operation_id": operation_id, "artifact": kind, "path": str(path), "sha256": digest}
