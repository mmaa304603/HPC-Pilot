"""FastAPI application for the restricted Spack v1 contract."""

from __future__ import annotations

# FastAPI evaluates these dependency defaults when building routes.
# ruff: noqa: B008
import hashlib
import hmac
import json
import re
import time
import uuid
from contextlib import asynccontextmanager
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, Header, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from starlette.exceptions import HTTPException

from hpc_pilot.api.spack_server.backend import Backend
from hpc_pilot.api.spack_server.models import NAME, Concretization, ServiceError
from hpc_pilot.api.spack_server.operations import Operations


class BodyLimit:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        body = bytearray()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            body.extend(message.get("body", b""))
            if len(body) > 16384:
                response = JSONResponse(
                    {
                        "error": {
                            "code": "request_too_large",
                            "message": "Request exceeds 16 KiB.",
                            "request_id": uuid.uuid4().hex,
                        }
                    },
                    status_code=413,
                )
                return await response(scope, receive, send)
            if not message.get("more_body", False):
                break
        sent = False

        async def replay():
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": bytes(body), "more_body": False}
            return await receive()

        await self.app(scope, replay, send)


def page(items, limit, cursor, binding):
    digest = hashlib.sha256(json.dumps([binding, items], sort_keys=True).encode()).hexdigest()
    offset = 0
    if cursor:
        match = re.fullmatch(r"([a-f0-9]{64}):([0-9]{1,9})", cursor)
        if not match or match[1] != digest:
            raise ServiceError(
                409, "stale_cursor", "Cursor does not match this inventory and query."
            )
        offset = int(match[2])
        if offset > len(items):
            raise ServiceError(422, "invalid_cursor", "Cursor is outside the result set.")
    end = offset + limit
    return {
        "items": items[offset:end],
        "next_cursor": f"{digest}:{end}" if end < len(items) else None,
    }


def create_app(settings, *, backend=None):
    backend = backend or Backend(settings)

    @asynccontextmanager
    async def lifespan(app):
        if any(p.is_symlink() for p in (settings.state_dir, *settings.state_dir.parents)):
            raise RuntimeError("Service state must not contain symlinks.")
        settings.state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        if settings.state_dir.stat().st_mode & 0o077:
            raise RuntimeError("Service state directory must have mode 0700.")
        backend.version()
        app.state.solver_ready = {
            name: backend.solver_ready(profile) for name, profile in settings.profiles.items()
        }
        app.state.operations = Operations(settings, backend)
        try:
            yield
        finally:
            app.state.operations.close()

    app = FastAPI(
        title="HPC Pilot Spack API",
        version="1.0.0",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.add_middleware(BodyLimit)

    def error_response(request, status, code, message):
        return JSONResponse(
            {"error": {"code": code, "message": message, "request_id": request.state.request_id}},
            status_code=status,
            headers={"WWW-Authenticate": "Bearer"} if status == 401 else {},
        )

    @app.middleware("http")
    async def request_context(request, call_next):
        request.state.request_id = uuid.uuid4().hex
        request.state.actor = "anonymous"
        try:
            response = await call_next(request)
        except Exception:
            response = error_response(
                request, 503, "service_unavailable", "Service could not complete the request."
            )
        route = request.scope.get("route")
        try:
            request.app.state.operations.audit(
                request_id=request.state.request_id,
                actor=request.state.actor,
                method=request.method,
                route=getattr(route, "path", "unmatched"),
                status=response.status_code,
            )
        except OSError:
            response = error_response(
                request, 503, "audit_unavailable", "Audit storage is unavailable."
            )
        response.headers["X-Request-ID"] = request.state.request_id
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(ServiceError)
    async def service_error(request, exc):
        return error_response(request, exc.status, exc.code, exc.message)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request, exc):
        return error_response(
            request, 422, "invalid_request", "Request fields do not match the API schema."
        )

    @app.exception_handler(HTTPException)
    async def http_error(request, exc):
        return error_response(request, exc.status_code, "http_error", "Unsupported request.")

    def identity(request: Request, authorization: Annotated[str, Header()] = ""):
        if authorization.startswith("Bearer ") and len(authorization) <= 1024:
            digest = hashlib.sha256(authorization[7:].encode()).hexdigest()
            for principal in settings.principals:
                if (
                    hmac.compare_digest(digest, principal.token_sha256)
                    and principal.expires_at > time.time()
                ):
                    request.state.actor = principal.name
                    return principal
        raise ServiceError(401, "unauthenticated", "Invalid or expired credential.")

    def operator(principal=Depends(identity)):
        if principal.role != "operator":
            raise ServiceError(403, "forbidden", "Concretization requires operator access.")
        return principal

    def profile_for(principal, profile_id):
        if profile_id not in principal.profiles:
            raise ServiceError(404, "not_found", "Profile is unavailable.")
        return settings.profiles[profile_id]

    def selected(
        profile_id: Annotated[str, Query(pattern="^" + NAME + "$")], principal=Depends(identity)
    ):
        return profile_for(principal, profile_id)

    prefix = "/v1/spack"

    @app.get(prefix + "/health")
    def health():
        return {"status": "ok"}

    @app.get(prefix + "/openapi.json")
    def schema(principal=Depends(identity)):
        return app.openapi()

    @app.get(prefix + "/capabilities")
    def capabilities(principal=Depends(identity)):
        return {
            "api_version": "1",
            "spack_version": settings.spack_version,
            "features": {
                "discovery": True,
                "concretization": principal.role == "operator"
                and any(app.state.solver_ready[name] for name in principal.profiles),
                "artifacts": principal.artifacts,
                "module_previews": False,
            },
            "solver_ready": {name: app.state.solver_ready[name] for name in principal.profiles},
            "limits": {
                "max_specs": 8,
                "page_size": 100,
                "operation_seconds": settings.timeout_seconds,
                "artifact_bytes": settings.output_bytes,
            },
        }

    @app.get(prefix + "/profiles")
    def profiles(principal=Depends(identity)):
        return {"items": [settings.profiles[name].public(name) for name in principal.profiles]}

    @app.get(prefix + "/architectures")
    def architectures(profile=Depends(selected)):
        return backend.query(profile, "architectures")

    @app.get(prefix + "/compilers")
    def compilers(profile=Depends(selected)):
        return backend.query(profile, "compilers")

    @app.get(prefix + "/providers")
    def providers(
        virtual: Annotated[str, Query(pattern="^" + NAME + "$")] = "mpi", profile=Depends(selected)
    ):
        return backend.query(profile, "providers", virtual=virtual)

    @app.get(prefix + "/packages")
    def packages(
        query: Annotated[str, Query(pattern=r"^[A-Za-z0-9_.-]{0,128}$")] = "",
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
        cursor: Annotated[str | None, Query(max_length=80)] = None,
        profile=Depends(selected),
        principal=Depends(identity),
    ):
        return page(
            backend.query(profile, "packages", query=query),
            limit,
            cursor,
            [principal.name, profile.revision, "packages", query],
        )

    @app.get(prefix + "/packages/{package_name}")
    def package(package_name: str, profile=Depends(selected)):
        if not re.fullmatch(NAME, package_name):
            raise ServiceError(422, "invalid_package", "Invalid package name.")
        return backend.query(profile, "package", name=package_name)

    @app.get(prefix + "/installations")
    def installations(
        name: Annotated[str, Query(pattern=r"^[A-Za-z0-9_.-]{0,128}$")] = "",
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
        cursor: Annotated[str | None, Query(max_length=80)] = None,
        profile=Depends(selected),
        principal=Depends(identity),
    ):
        return page(
            backend.query(profile, "installations", name=name),
            limit,
            cursor,
            [principal.name, profile.revision, "installations", name],
        )

    @app.get(prefix + "/modules")
    def modules(
        installation_id: Annotated[str, Query(pattern=r"^[a-z0-9]{32}$")],
        system: Literal["lmod", "tcl"] = "lmod",
        profile=Depends(selected),
    ):
        return backend.query(profile, "modules", installation_id=installation_id, system=system)

    @app.get(prefix + "/configuration-summary")
    def summary(profile=Depends(selected)):
        return backend.query(profile, "configuration-summary")

    @app.post(prefix + "/concretizations", status_code=202)
    def concretize(
        body: Concretization,
        request: Request,
        idempotency_key: Annotated[str, Header(pattern=r"^[A-Za-z0-9_.:-]{1,128}$")],
        principal=Depends(operator),
    ):
        profile = profile_for(principal, body.profile_id)
        if not app.state.solver_ready[body.profile_id]:
            raise ServiceError(
                503, "solver_unavailable", "The host solver needs administrator preparation."
            )
        for spec in body.root_specs:
            root = re.match(NAME, spec)
            if root is None or root[0] not in profile.allowed_roots:
                raise ServiceError(
                    403, "package_forbidden", "Root package is outside this profile."
                )
        return request.app.state.operations.submit(principal, profile, body, idempotency_key)

    @app.get(prefix + "/operations/{operation_id}")
    def operation(operation_id: str, request: Request, principal=Depends(identity)):
        return request.app.state.operations.get(operation_id, principal)

    @app.get(prefix + "/operations/{operation_id}/result")
    def result(operation_id: str, request: Request, principal=Depends(identity)):
        return request.app.state.operations.result(operation_id, principal)

    @app.get(prefix + "/operations/{operation_id}/artifacts/{kind}")
    def artifact(operation_id: str, kind: str, request: Request, principal=Depends(identity)):
        data, digest = request.app.state.operations.artifact(operation_id, principal, kind)
        return Response(
            data, media_type="application/octet-stream", headers={"X-Artifact-SHA256": digest}
        )

    @app.delete(prefix + "/operations/{operation_id}")
    def cancel(operation_id: str, request: Request, principal=Depends(operator)):
        return request.app.state.operations.cancel(operation_id, principal)

    return app
