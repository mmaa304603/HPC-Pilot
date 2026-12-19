"""Trusted operational interface. Initialize only in a credential-owning host.

No default administrator, ambient role, bearer credential or public listener is
installed. See the API README for the boundary and prototype limitations.
"""

from hpc_pilot.api.operations.contracts import (
    ApprovalInfo,
    Authenticator,
    Backend,
    BackendIdentity,
    Classification,
    ExecutionContext,
    InputField,
    Operation,
    OperationError,
    OperationPlan,
    OperationResult,
    OperationScope,
    Policy,
    PolicyDecision,
    PolicyRequest,
    Principal,
    ResourceGrant,
)
from hpc_pilot.api.operations.executor import OperationExecutor
from hpc_pilot.api.operations.security import (
    AdministratorAuthenticator,
    AdministratorCredential,
    LocalAdministratorPolicy,
    credential_digest,
)
from hpc_pilot.api.operations.slurm import (
    AdministratorBackendConfig,
    AdministratorSlurmBackend,
    slurm_operations,
)

__all__ = [
    "AdministratorAuthenticator",
    "AdministratorBackendConfig",
    "AdministratorCredential",
    "AdministratorSlurmBackend",
    "ApprovalInfo",
    "Authenticator",
    "Backend",
    "BackendIdentity",
    "Classification",
    "ExecutionContext",
    "InputField",
    "LocalAdministratorPolicy",
    "Operation",
    "OperationError",
    "OperationPlan",
    "OperationExecutor",
    "OperationResult",
    "OperationScope",
    "Policy",
    "PolicyDecision",
    "PolicyRequest",
    "Principal",
    "ResourceGrant",
    "credential_digest",
    "slurm_operations",
]
