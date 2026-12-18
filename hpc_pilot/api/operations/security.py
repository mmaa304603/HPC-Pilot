"""Explicit, provisioned administrator authentication and local policy."""

from __future__ import annotations

import hashlib
import hmac
import math
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

from hpc_pilot.api.operations.contracts import (
    OperationError,
    PolicyDecision,
    PolicyRequest,
    Principal,
)
from hpc_pilot.rbac import Role


def credential_digest(credential: str) -> str:
    """Provision with secrets.token_urlsafe(32), delivered outside agent arguments."""
    if type(credential) is not str or not 32 <= len(credential) <= 4096:
        raise OperationError("authentication_failed")
    return hashlib.sha256(credential.encode()).hexdigest()


@dataclass(frozen=True)
class AdministratorCredential:
    principal: Principal
    digest: str = field(repr=False)
    expires_at: float


class AdministratorAuthenticator:
    """Server-owned credential records; never trusts actor/role strings or env vars.

    This is a local prototype credential verifier, not an HTTP authentication
    server. An IdP-backed authenticator can implement the same protocol later.
    """

    def __init__(
        self, records: Iterable[AdministratorCredential], *, clock: Callable[[], float] = time.time
    ) -> None:
        self._records = tuple(records)
        self._clock = clock
        self._revoked: set[str] = set()
        self._lock = threading.Lock()
        if not self._records or len({r.digest for r in self._records}) != len(self._records):
            raise ValueError("Provision distinct administrator credentials explicitly.")
        for record in self._records:
            if (
                record.principal.role < Role.ADMIN
                or len(record.digest) != 64
                or any(c not in "0123456789abcdef" for c in record.digest)
                or not math.isfinite(record.expires_at)
            ):
                raise ValueError("Invalid administrator credential record.")

    def authenticate(self, credential: str) -> Principal:
        digest = credential_digest(credential)
        with self._lock:
            for record in self._records:
                if hmac.compare_digest(digest, record.digest):
                    if (
                        record.expires_at <= self._clock()
                        or record.principal.actor_id in self._revoked
                    ):
                        break
                    return record.principal
        raise OperationError("authentication_failed")

    def revoke(self, actor_id: str) -> None:
        """Trusted management operation; revocation is checked on every request."""
        with self._lock:
            self._revoked.add(actor_id)


class LocalAdministratorPolicy:
    """Explicit opt-in local policy after mandatory role, scope and approval checks.

    The executor enforces its own checks even if a custom policy allows everything.
    Unconfigured policy, malformed decisions and evaluation errors always deny.
    """

    def evaluate(self, request: PolicyRequest) -> PolicyDecision:
        return PolicyDecision(
            request.context.principal.role >= Role.ADMIN
            and request.context.backend.mode == "dedicated_administrator"
        )
