# HPC Pilot service APIs

Clients, CLI commands, and host setup for Slurm, Warewulf, and Spack. The agent's
service tools use these same Python clients; no LLM is needed for API commands.

| Service | API | Coverage |
| --- | --- | --- |
| Slurm | Native `slurmrestd` | Scheduler reads and mutations; accounting where `slurmdb` endpoints are enabled |
| Warewulf | Native `warewulfd` | Nodes, profiles, images, overlays, and overlay text files |
| Spack | HPC-Pilot gateway | Software/toolchain discovery, installed inventory, asynchronous concretization and artifacts |

Slurm and Warewulf preserve native payloads and discover supported operations
from the deployed OpenAPI schema. There are no local compatibility tables or
CLI fallbacks. Spack runs on the gateway host; clients do not need it installed.
The agent exposes a subset of client operations, documented in the
[project README](../../README.md#service-coverage).

## Getting started

Use an installed HPC-Pilot environment. For installation, missing pip/pytest,
sudo interpreter selection, and package updates, see the
[environment setup guide](../README.environments.md).
Run checkout-relative commands below from the repository root.

1. Create, edit, and select your API YAML as shown below.
2. Prepare the required services using their setup sections.
3. Check each service with `slurm ping`, `warewulf nodes`, and `spack capabilities`.
4. Run `hpc-pilot health` to check access through the agent's client configuration.

`hpc-pilot-api` is equivalent to `python -m hpc_pilot.api`.
`hpc-pilot slurm ...`, `hpc-pilot warewulf`, and `hpc-pilot spack ...` use the
application dispatcher, including RBAC and auditing. The API CLI and direct
Python clients rely on service authorization and bypass that dispatcher.

## Configuration and authentication

Create your own file from [api.example.yaml](api.example.yaml); its location is
your choice. For example:

```bash
cp -n hpc_pilot/api/api.example.yaml hpc_pilot/api/api.yaml
# Edit the copied YAML for your site.
python -m hpc_pilot.api config use ./hpc_pilot/api/api.yaml
python -m hpc_pilot.api config validate
python -m hpc_pilot.api config path
```

For an existing file, just run `config use /path/to/api.yaml`. Selection validates
and remembers the absolute path without copying or rewriting the file. Subsequent
calls read its latest contents; a missing or invalid selected file fails without
falling back. `config validate` checks structure and client options. Follow it
with service checks to verify authentication and connectivity.

| YAML section | Purpose |
| --- | --- |
| `clusters.<name>.<service>.client` | URL, timeout, credential path, and service-specific identity/version options |
| `clusters.<name>.slurm.server` | Slurm setup policy, including optional accounting |
| `clusters.<name>.spack.server` | Spack paths, approved profiles, identities, and execution limits |
| `default_cluster` | Default API cluster |

No API settings belong in application `config.yaml`. The saved selection is
`~/.hpc-pilot/api/active-config`; before selection, the default YAML path is
`~/.hpc-pilot/api/api.yaml`. `HPC_PILOT_HOME` relocates runtime metadata and
credentials. Configuration commands are `use PATH`, `path`, `validate`, and
optional `init` (create defaults without overwriting an existing file). Only YAML
configuration is supported; INI migration and alternate file-selection flags
are not supported.

Use `--cluster NAME` before the service name in the API CLI. Service options go
before the operation:

```bash
python -m hpc_pilot.api --cluster default slurm --timeout 20 ping
```

### Credentials

| Service | Default address | Credential source |
| --- | --- | --- |
| Slurm | `127.0.0.1:6820` | Local temporary JWT or a private `SLURM_JWT` file |
| Warewulf | `127.0.0.1:9873` | API username and saved `WAREWULF_API_PASSWORD` |
| Spack | `127.0.0.1:8765` | Saved `SPACK_API_TOKEN` |

Keep secrets out of YAML. Warewulf and Spack setup save mode-`0600` credential
files under `~/.hpc-pilot/api/credentials/`. Named clusters use a `<cluster>/`
subdirectory; `client.credentials_file` can select an explicit private path.

For local Slurm, use these fields under `clusters.<name>.slurm.client`:

```yaml
credentials_file: ''
allow_local_token: true
user: ''  # Current Unix account.
```

The client obtains a fresh `scontrol token` JWT per client instance, reuses it
for that operation's HTTP requests, and keeps it only in memory. No `slurm.env`
is needed or read in this mode. `setup_slurm` prepares authentication and tests
it once; it is not called during tool execution and does not save its test JWT.

For remote Slurm, set `allow_local_token: false` and provide a private credential
file containing `export SLURM_JWT='...'`. A blank path in file-only mode uses the
default `slurm.env`. An explicit file is authoritative: missing, empty, or rejected
credentials never trigger local issuance. Renew external tokens when they expire;
recreate long-lived clients after expiry. Tokens are not passed to the LLM.

The standalone API CLI also accepts service environment overrides (`SLURM_JWT`,
`SLURM_USER`, `WAREWULF_API_USER`, `WAREWULF_API_PASSWORD`, `SPACK_API_TOKEN`, and
service `*_REST_URL` variables). Its precedence is options → environment → YAML.
Agent tools use the selected cluster settings and ignore those global overrides.
This can explain why a CLI works while an agent call fails.

## Slurm setup and usage

Run setup on the active controller, through sudo from your regular account:

```bash
sudo "$(python -c 'import sys; print(sys.executable)')" -m hpc_pilot.api.setup_slurm
python -m hpc_pilot.api slurm versions
python -m hpc_pilot.api slurm ping
python -m hpc_pilot.api slurm capabilities
python -m hpc_pilot.api slurm nodes
python -m hpc_pilot.api slurm jobs
python -m hpc_pilot.api slurm partitions
```

Setup uses `/etc/slurm/slurm.conf`, prepares JWT authentication, and starts a
localhost REST listener. It can restart `slurmctld`, local `slurmdbd`, and
`slurmrestd`; schedule it accordingly. Included configurations and remote
accounting require site-specific setup. Sudo reads the invoking user's selected
YAML; explicitly pass `HPC_PILOT_HOME` through sudo if you customized it.

| Interface | Operations |
| --- | --- |
| API CLI reads | Ping, nodes, jobs, partitions, reservations, diagnostics, shares, configuration, capabilities; accounting ping, jobs, accounts, associations, users, clusters, TRES, QOS where supported |
| Additional Python methods | Node/job updates, submit/cancel/requeue, partition updates, reservation create/update/delete, reconfigure; accounting account/association/user/QOS updates |

Use `slurm --help` and `slurm accounting --help` for arguments. Native mutation
bodies must match the server schema. The API CLI exposes Slurm reads only;
the trusted operational interface below exposes one typed write prototype.
`scheduler_api_version` and `accounting_api_version` select versions independently.
Blank values inherit the legacy `api_version` setting; explicit `auto` overrides
that fallback and requires exactly one advertised version in that namespace.
For multiple versions, pin an advertised `v0.0.XX` for each namespace.
Discovery never changes the configured settings or selects the newest version.
The CLI supports `--scheduler-api-version`, `--accounting-api-version`, and
`slurm versions --namespace slurmdb` (the default namespace is `slurm`).

`capabilities` reports each namespace's advertised versions, selection errors,
and paths; it does not establish backend health or authorization. Its legacy
`api_version` field remains the selected scheduler version, or null if selection
is unresolved. The top-level `paths` combines only selected namespace versions.
Local batch deployment contracts and reports live in the Git-ignored
`batch_deployments/` folder, including prerequisites, error codes, configuration
migration, and a read-only test-cluster verification procedure.

### Accounting is optional

Scheduler operations use `/slurm/...`; accounting uses `/slurmdb/...`.
A successful ping does not establish accounting availability.

Managed accounting setup requires configured local Slurm accounting and the
modern `openapi/slurmdbd` plugin. Set `slurm.server.accounting: true` and rerun
setup only when those prerequisites are met. Older versioned database plugins,
such as `openapi/dbv0.0.38`, are currently rejected by automated setup and need
site-specific configuration alongside the scheduler plugin.

If accounting reports `namespace_unavailable`, the server advertises no
accounting endpoints. Check the database plugin and service configuration;
choosing a version alone cannot add endpoints. Discovery alone cannot determine
whether the plugin is missing, disabled, or hidden by a proxy. Setup reports
`plugin_unavailable` only after probing the installed plugin list.

### Declarative operational workflows

[`workflows/`](workflows/README.md) executes version 2 runbooks through the trusted
operation contracts. It propagates preview/apply through nested iterations,
uses structured bounded polling, journals actions in a private SQLite store,
and reserves resources across interruption. Resume revalidates identity, inputs,
authority and prior results; uncertain writes use verification-only reconciliation.
Legacy runbooks and old JSON run records remain disabled for execution/resume.

Run `python -m hpc_pilot.api.workflows.demo` for a self-contained mock demonstration
with no Slurm connection. See the workflow guide for schema, host integration,
approval/recovery behavior and single-host coordination limitations.

### Trusted Slurm operational interface

[`operations/`](operations/) supplies an authenticated execution boundary above
the existing native client. It does not install a listener or replace
`slurmrestd`. Trusted host code explicitly provisions administrator credential
digests, application roles, exact cluster/resource grants, backend bindings and
a policy provider. No environment role or caller-supplied identity establishes
authority. The dedicated backend account must already have the necessary native
Slurm authority; this package neither grants nor bypasses that authority.

`OperationExecutor` authenticates each call and validates typed, bounded inputs,
role, authority, resource scope, policy and required approval before connecting.
`ExecutionContext` separates the requesting actor from the native backend
identity. Missing policy, denial, malformed decisions and evaluation exceptions
fail closed. `PolicyRequest.to_dict()` is the input contract for a future OPA
adapter; no OPA integration is installed in this batch.

The initial catalog contains only `slurm.node.inspect` and `slurm.node.drain`.
Drain accepts one literal node and a bounded reason, requires a distinct
authorized approver, consumes approval before dispatch, and performs one read
to verify the drain flag and reason. Preview makes no backend request; native
acceptance and verified completion have separate result states. Neither drain
acceptance nor verification establishes that running jobs have finished.
Uncertain writes are never retried automatically.

The tool bridges `hpc_slurm_node_inspect` and `hpc_slurm_node_drain` require
`executor.bind(authenticated_credential)` in trusted host code. They fail closed
without that binding. Generic node/job update, job submit and job cancel tools
are disabled, including direct wrapper calls; `_api.mutation("slurm", ...)`
also rejects them. Callers must migrate to registered typed operations as those
operations are implemented. Low-level `SlurmClient` mutations remain available
only as internal credential-owning adapter code.

Keep privileged credentials and runtime construction outside agent-controlled
code. This is a request boundary, not a sandbox against arbitrary Python running
in the credential-owning process. Legacy diagnostic reads and the API CLI still
use their existing native credentials and are outside this new boundary; do
not place the dedicated administrative credentials in their configuration.

Approvals currently live in one executor process, expire after five minutes,
and bind the requester, operation revision, arguments, grants, cluster and
backend configuration. They cannot be shared across workers or restored after a
restart. A durable approval store, authenticated gateway and identity-provider
integration remain future work. The `Authenticator` and `Backend` protocols
preserve the option of native per-user identities without enabling researcher
self-service in this administrator-only prototype.

Local setup, verification and next-batch instructions are in
[`batch_deployments/SLURM_BATCH2_DEPLOYMENT.md`](batch_deployments/SLURM_BATCH2_DEPLOYMENT.md).
That folder and `tests/` remain Git-ignored by explicit project preference;
they must be distributed separately to reproduce the local test suite.

## Warewulf setup and usage

Setup requires Warewulf 4.6.1+ and HPC-Pilot's `bcrypt` dependency:

```bash
sudo "$(python -c 'import sys; print(sys.executable)')" -m hpc_pilot.api.setup_warewulf
python -m hpc_pilot.api warewulf nodes
python -m hpc_pilot.api warewulf profiles
python -m hpc_pilot.api warewulf images
python -m hpc_pilot.api warewulf overlays
python -m hpc_pilot.api warewulf node-overlays cpu01
python -m hpc_pilot.api warewulf capabilities
```

Setup enables the localhost API, creates/reuses the API account and password,
and restarts `warewulfd`, briefly interrupting provisioning requests. The API
account is separate from your Linux login.

| Interface | Operations |
| --- | --- |
| API CLI reads | Inventory, raw node configuration, node fields, assigned overlays, overlay files, schema/capabilities |
| Additional Python methods | Node/profile create/update/delete, image import/rename/build/delete, overlay create/delete/build, text-file write/delete |

Extended reads and writes check the native schema; available fields and methods
depend on the server. There is no separate Warewulf gateway or `wwctl` fallback.

- **Overlay builds target nodes.** `build_overlays("cpu01")` builds that node's
  assigned system/runtime overlays, including profile assignments. The agent
  requires one explicit node; the Python client also supports all-node builds.
- Node/profile writes use native `node`/`profile` envelopes. PUT may replace;
  PATCH uses Warewulf merge semantics.
- Node/profile creation and file writes default to `create_only=True`, requiring the server's
  conditional-write header support. Use `create_only=False` only when replacement
  is intended. Overlay file operations handle text, not arbitrary binary uploads.
- Image imports use registry URIs such as `docker://rockylinux:9`. Imports/builds
  are synchronous; allow enough time and inspect state after interrupted writes.

Inventory is not provisioning status. Power control, DHCP/TFTP/NFS management,
image shell commands, software installation inside images, and overlay Git
history are outside this adapter's supported operations.

## Spack setup and usage

Follow the [Spack gateway guide](spack_server/README.md#host-configuration-and-setup)
to prepare Spack 0.23.1, its solver runtime, and an approved profile. Then:

```bash
python -m hpc_pilot.api spack capabilities
python -m hpc_pilot.api spack profiles
python -m hpc_pilot.api spack packages --profile generic-gcc --query zlib
python -m hpc_pilot.api spack concretize --profile generic-gcc --spec zlib \
  --idempotency-key zlib-request-1
python -m hpc_pilot.api spack operation OPERATION_ID
python -m hpc_pilot.api spack result OPERATION_ID
```

Choose a profile returned by your gateway and replace `OPERATION_ID` with the
accepted request's ID. A profile is administrator-approved solver policy, not a
Spack environment. Poll until success before requesting results or artifacts.
Concretization does not install software. See the gateway guide for compiler
configuration, lockfile downloads, cancellation, and retry semantics.

## Python clients

All three clients have factories in `clients.py`:

```python
from hpc_pilot.api.clients import make_slurm_client, make_warewulf_client, make_spack_client

slurm = make_slurm_client()
print(slurm.query("ping"))
warewulf = make_warewulf_client()
print(warewulf.node_overlays("cpu01"))
spack = make_spack_client()
print(spack.query("profiles"))
```

Factories accept `settings`, `overrides`, `credentials`, and `environ`. Explicit
credentials are authoritative. Pass `environ={}` for cluster-scoped integration
so global overrides cannot redirect requests. Factory construction makes no HTTP
request, though Slurm may obtain a local token. Slurm/Warewulf `schema()` and
`capabilities()` inspect the deployed contract; `schema(refresh=True)` refreshes
the instance cache. Endpoint checks do not validate every payload field.

Use `hpc_pilot.dispatch.invoke` when integrating existing agent tools so role
checks, previews, and audit records apply. The new Slurm operational tools also
require the authenticated executor binding described above; dispatcher checks
alone do not authorize them. Direct native clients execute mutations immediately
and belong only in trusted credential-owning code.

## Updates and troubleshooting

Client YAML edits take effect on the next call. Server edits require the relevant
setup command; Spack needs `--apply` to regenerate its installed `server.yaml`.
That file is deployment output; edit the selected API YAML for routine changes.
Native Slurm/Warewulf configuration still belongs to those services.

Setup creates localhost listeners. For remote use, configure a tunnel or a
site-managed endpoint; changing the client URL does not expose a server.
See the [Spack tunnel example](spack_server/README.md#remote-client).

| Symptom | Next step |
| --- | --- |
| YAML valid, calls fail | Run service checks; validation does not test credentials, server paths, or network access |
| Agent fails but API CLI works | Compare active cluster/YAML and remove unintended CLI environment overrides; check the agent's Unix user |
| Missing Slurm credential file | Choose local JWT mode on the controller, or provision the configured token file for remote use |
| Slurm token issuance/401 failure | Check controller JWT setup and current Unix identity; renew external tokens or unset an expired CLI `SLURM_JWT` override |
| Slurm `found []` for accounting | Enable accounting REST endpoints; see [Accounting is optional](#accounting-is-optional) |
| Unsupported endpoint/header | Inspect `capabilities`/`schema`; use operations supported by the deployed service |
| Warewulf 401/403 | Check API credentials and allowed source subnets |
| Spack token/solver errors | Follow the [gateway troubleshooting guide](spack_server/README.md#troubleshooting) |
| Connection refused | Check listener, service status, selected URL, and tunnel |
| `invalid choice`, missing `crypt`, or stale commands | Check the loaded package and [update the installed code](../README.environments.md#updating-installed-code) |
| Setup fails after changes | Inspect current service logs; setup does not roll back applied changes |

## Code and tests

Clients live in `slurm.py`, `warewulf.py`, and `spack.py`; shared configuration
and authentication in `config.py` and `clients.py`; CLI adapters in `_cli_*.py`;
host setup in `setup_*.py`. The Spack server is in [spack_server/](spack_server/README.md).

From a writable development environment:

```bash
python -m pip install -e '.[dev,spack-api]' httpx
python -m pytest hpc_pilot/api/tests -q
```

Tests use temporary files and mock services, not a live cluster. This local tests
directory remains gitignored. API CLI exit codes are `0` for success, `1` for
service/configuration errors, and `2` for usage errors. The
[archived README](readme_legacy.md) is historical reference only.
