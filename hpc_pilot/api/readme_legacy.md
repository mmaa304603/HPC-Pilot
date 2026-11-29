# HPC Pilot service APIs

CLI commands and Python clients for Slurm, Warewulf, and the HPC Pilot Spack
gateway. No LLM is required.

## Getting started

Start with the [Python environment guide](README.python-environments.md) for
development, service installation, sudo interpreter selection, updates, and cleanup.
Run these commands from the repository root.

```bash
python -m hpc_pilot.api config init
python -m hpc_pilot.api --help
```

Run setup on the service host through sudo from your regular account. Run client
commands as your regular user. The setup examples below explicitly select the
active interpreter; choose a compatible environment using the environment guide.

## Configuration and authentication

Edit `~/.hpc-pilot/api/config.ini`; [config.example.ini](config.example.ini)
lists all supported settings. `config init` preserves an existing file.

| Service | Default URL | Authentication |
| --- | --- | --- |
| Slurm | `127.0.0.1:6820` | Local `scontrol token`, or `SLURM_JWT` and `SLURM_USER` |
| Warewulf | `127.0.0.1:9873` | Saved credentials, or `WAREWULF_API_USER` and `WAREWULF_API_PASSWORD` |
| Spack | `127.0.0.1:8765` | Saved bearer token, or `SPACK_API_TOKEN` |

- Keep credentials out of the INI. Setup saves Warewulf and Spack credentials in
  `~/.hpc-pilot/api/credentials/{warewulf,spack}.env` with mode `0600`.
- Select another INI with `--config` or `HPC_PILOT_API_CONFIG`.
  `HPC_PILOT_HOME` changes the base runtime directory.
- Connection precedence: CLI options → environment → INI → defaults.
  URL overrides are `SLURM_REST_URL`, `WAREWULF_REST_URL`, and `SPACK_REST_URL`.
- Put connection options before the operation:
  `python -m hpc_pilot.api slurm --url headnode:6820 --timeout 20 ping`.
- Use `url`, not the obsolete `port` setting. Unknown settings are rejected.

Setup creates localhost listeners. Remote clients need an SSH tunnel or a
site-configured remote endpoint; changing the INI does not expose the server.
Spack accepts HTTP only on localhost, or HTTPS for a remote endpoint. See its
[tunnel example](spack_server/README.md#remote-client).

## Python clients

Each of Slurm, Warewulf, and Spack has a Python client and a
factory in `clients.py`; CLI adapters use the same factories. Construct the
clients from existing configuration and credentials:

```python
from hpc_pilot.api.clients import (
    make_slurm_client,
    make_warewulf_client,
    make_spack_client,
)

slurm = make_slurm_client()
slurm_nodes = slurm.query("nodes")

warewulf = make_warewulf_client()
provisioned_nodes = warewulf.query("nodes")

spack = make_spack_client()
profiles = spack.query("profiles")
```

Use only the clients needed by your application. Factory construction makes no
HTTP requests and does not import the agent runtime; Slurm may issue a local
JWT unless `allow_local_token = false`. Requests and results follow each service's
native API. Service-specific behavior is described in the sections below.

All three factories accept `settings`, `overrides`, `credentials`, and `environ`.
Precedence is explicit overrides → environment → supplied service settings
(or the default INI when settings are omitted).

| Service | Factory | Explicit credential key |
| --- | --- | --- |
| Slurm | `make_slurm_client` | `SLURM_JWT` |
| Warewulf | `make_warewulf_client` | `WAREWULF_API_PASSWORD` |
| Spack | `make_spack_client` | `SPACK_API_TOKEN` |

Usernames belong in the service settings. Explicit `credentials` are authoritative:
missing values never fall back to another identity's environment, saved file, or
local Slurm token. Pass `environ={}` for cluster-scoped calls so global URL/user/version
overrides cannot redirect them. No factory changes the process environment. Each
service also accepts a `credentials_file` setting; blank uses the default private
file in `api/credentials/`.

## Slurm setup and usage

On the active controller:

```bash
sudo "$(python -c 'import sys; print(sys.executable)')" -m hpc_pilot.api.setup_slurm
python -m hpc_pilot.api slurm versions
python -m hpc_pilot.api slurm ping
python -m hpc_pilot.api slurm nodes
python -m hpc_pilot.api slurm jobs
python -m hpc_pilot.api slurm partitions
```

Setup installs/checks the REST package, configures JWT authentication, starts
`slurmrestd`, and verifies access. It uses `/etc/slurm/slurm.conf` and supports
local accounting. JWT configuration changes can restart `slurmctld` and local
`slurmdbd`; schedule setup accordingly. Included configurations and remote
accounting need site-specific setup.

Append a node name, job ID, or partition name to inspect one resource. A blank
Slurm `user` selects the current Linux account. Set `api_version` to the site's
selected REST API version (`v0.0.XX`, distinct from the Slurm release).
`api_version = auto` works only when the requested namespace advertises exactly
one version; multiple versions require an explicit selection. The client validates
each operation's HTTP method and path against the server's cached `/openapi.json`.
Explicit `SLURM_JWT` values override automatic tokens. Set `allow_local_token = false`
on API-only clients to disable the local `scontrol token` fallback.

```bash
python -m hpc_pilot.api slurm capabilities
python -m hpc_pilot.api slurm reservations
python -m hpc_pilot.api slurm diag
python -m hpc_pilot.api slurm accounting accounts
python -m hpc_pilot.api slurm accounting jobs 12345
```

Accounting requires native `/slurmdb/<version>/...` endpoints. For managed setup,
set `[slurm] accounting = true` before running `setup_slurm`; it enables both
`slurmctld` and `slurmdbd` REST plugins and verifies authenticated database ping.
This requires configured local Slurm accounting and the modern `slurmdbd` API
plugin. Legacy plugins and remote accounting still require site-specific setup.
Setup can restart services as described above; changing client configuration alone
does not change a running service.

### Slurm Python client

Slurm client returns native JSON, including warnings, with no local models or
version compatibility matrix. Use `schema()` to inspect native request fields and
`capabilities()` to inspect advertised paths/methods. `schema(refresh=True)` refreshes
the per-client cache after a server change. Paths absent from the selected version
raise `SlurmAPIError(code="unsupported_operation")`; missing namespace/version
raises `version_unavailable`. There is no command-execution fallback.

Python mutation methods accept native request dictionaries:

| Scheduler | Accounting |
| --- | --- |
| `update_node`, `update_job`, `cancel_job`, `submit_job`, `requeue_job` | `update_accounts`, `update_associations`, `update_users`, `update_qos` |
| `update_partitions`, `create_reservation`, `update_reservations`, `delete_reservation`, `reconfigure` | Create/update semantics follow the deployed native schema |

These are low-level clients: callers must enforce HPC-Pilot permissions, previews,
and approvals before sending mutations. Bodies retain the deployed server's field
names and envelopes; hold/release payloads must match that schema. Endpoint checks
are not payload validation or an authorization decision. The API CLI exposes reads
only for Slurm; the new Python mutation methods do not yet change the existing
agent tools in `hpc_pilot/tools/` to use REST.

## Warewulf setup and usage

Setup requires Warewulf 4.6.1+ and the compatible setup environment described in
the [environment guide](README.python-environments.md#choose-an-environment).

```bash
sudo "$(python -c 'import sys; print(sys.executable)')" -m hpc_pilot.api.setup_warewulf
python -m hpc_pilot.api warewulf nodes
python -m hpc_pilot.api warewulf profiles
python -m hpc_pilot.api warewulf images
python -m hpc_pilot.api warewulf overlays
python -m hpc_pilot.api warewulf capabilities
python -m hpc_pilot.api warewulf schema
python -m hpc_pilot.api warewulf node-raw node01
python -m hpc_pilot.api warewulf node-fields node01
python -m hpc_pilot.api warewulf node-overlays node01
python -m hpc_pilot.api warewulf overlay-file site /etc/hosts.ww --render node01
```

Setup enables the existing
listener's localhost API, creates/reuses the configured API account and password,
restarts `warewulfd`, and saves the listener URL. Restarting briefly interrupts
provisioning requests. The API account is separate from your Linux login.
Append an identifier to inspect one resource.

### Warewulf Python client

The adapter calls the existing `warewulfd` REST API. It requires no additional
gateway, `wwctl` installation on the client, local data models, or version matrix.
Authentication continues to use `make_warewulf_client()` and the shared credential
configuration described above.

| Area | Client methods |
| --- | --- |
| Discovery | `schema`, `capabilities` |
| Inventory | `query("nodes" / "profiles" / "images" / "overlays", identifier=None)` |
| Node details | `node_raw`, `node_fields`, `node_overlays` |
| Nodes | `create_node`, `update_node`, `delete_node` |
| Profiles | `create_profile`, `update_profile`, `delete_profile` |
| Images | `import_image`, `rename_image`, `build_image`, `delete_image` |
| Overlays | `create_overlay`, `delete_overlay`, `build_overlays` |
| Overlay files | `overlay_file`, `write_overlay_file`, `delete_overlay_file` |

`schema()` reads `/api/docs/openapi.json` and caches it per client;
`schema(refresh=True)` refreshes it. `capabilities()` lists the advertised native
paths and methods. Extended reads and all writes check their endpoint and method
against that schema; unavailable operations raise
`WarewulfAPIError(code="unsupported_operation")`. The original four inventory
queries remain usable without schema discovery. Responses retain native JSON,
including strings and arrays returned by overlay builds. Endpoint checks do not
validate all payload fields or grant permission to change the cluster.

Node and profile methods accept complete native request bodies with their
`node` or `profile` envelope. Consult the deployed schema for fields; PATCH uses
Warewulf's merge semantics, so do not assume that an empty value clears a field.
For example, after the caller has authorized the change:

```python
from hpc_pilot.api.clients import make_warewulf_client

warewulf = make_warewulf_client(overrides={"timeout": 300})
warewulf.create_node("node01", {"node": {"profiles": ["compute"]}})
warewulf.update_node("node01", {"node": {"profiles": ["compute", "gpu"]}})
warewulf.import_image("rocky9", {"uri": "docker://rockylinux:9"})
warewulf.build_image("rocky9")
warewulf.write_overlay_file("site", "/etc/motd", "Managed by HPC-Pilot\n")
warewulf.build_overlays("node01")
```

The example assumes the referenced profiles and overlay already exist. Native
image import accepts OCI registry `docker://` URIs; it does not upload local image
files from the client.
`create_node`, `create_profile`, and `write_overlay_file` default to
`create_only=True`, sending native `If-None-Match: *` only when the endpoint
advertises that header. Otherwise they raise `unsupported_feature` before writing.
Set `create_only=False` explicitly when replacement is intended; PUT can replace
an existing node/profile, whereas PATCH updates it. Header support and overlay
file writes were added in [Warewulf 4.6.3](https://warewulf.org/docs/v4.6.x/release/v4.6.3.html).
The server schema determines what this installation supports.

`overlay_file` returns native `contents` and file metadata; `write_overlay_file`
sends text in the native `content` field. Paths may be relative to the overlay or
start with `/`; traversal, backslashes, control characters, and literal `%`/`+`
are rejected to avoid ambiguous decoding by the server. This is a text-file API,
not a binary upload or arbitrary remote file API. `force` and `cleanup` default to
false on deletion. `build_overlays()` with no identifier builds for all nodes.

Imports and builds run synchronously and may need a longer timeout. Requests are
never retried automatically; after a timeout or interrupted mutation, inspect
server state before retrying. Native writes execute immediately. The Warewulf CLI
exposes inspection commands; mutations are available through the Python client.

This covers the native API pieces needed for node/profile management, image
import/build/delete, and overlay editing/building. Bulk node operations would use
individual requests and are not atomic. The current AI `node_status` tool uses
`wwctl node list`, which inventory queries cover; actual `wwctl node status`
provisioning status is a separate capability. Power control, DHCP/TFTP/NFS configuration,
service status, image shell commands/Spack installation, and Git-based overlay
history/revert are not provided by these native endpoints. They need separate
service support or later orchestration. Existing AI tools and workflows are
unchanged in this update.

## Spack setup and usage

Follow the [Spack gateway setup guide](spack_server/README.md#host-configuration-and-setup)
to prepare the server and an approved profile. It supports Spack 0.23.1, package
and toolchain discovery, installed-software inventory, and asynchronous
concretization. The client does not require a local Spack installation.

```bash
python -m hpc_pilot.api spack capabilities
python -m hpc_pilot.api spack profiles
python -m hpc_pilot.api spack packages --profile generic-gcc --query zlib
python -m hpc_pilot.api spack concretize --profile generic-gcc --spec zlib
python -m hpc_pilot.api spack operation OPERATION_ID
python -m hpc_pilot.api spack result OPERATION_ID
python -m hpc_pilot.api spack lockfile OPERATION_ID --output spack.lock
```

Use a profile returned by `profiles`. Concretization returns an operation ID;
replace `OPERATION_ID` with it. The gateway resolves dependencies and returns
artifacts; it does not install packages or launch build jobs.

## Troubleshooting

| Problem | Check |
| --- | --- |
| CLI rejects a documented operation with `invalid choice` | Check the imported package path and [update the installed client](README.python-environments.md#updating-installed-code); this error occurs before an API request |
| Connection refused | Service status, listener, URL, and SSH tunnel |
| Slurm token failure | Controller access and JWT configuration; unset expired `SLURM_JWT` |
| Warewulf HTTP 401/403 | API credentials and allowed source subnets |
| Spack HTTP 401/403 | Token expiration, profile grants, role, and artifact permission |
| Spack solver unavailable/timeout | `capabilities`, `spack_python`, and execution limits; see the gateway guide |
| Setup failure | Inspect service logs and correct the cause; applied changes remain in place |

## Code and tests

| Files | Purpose |
| --- | --- |
| `cli.py`, `_cli_<service>.py` | Shared CLI dispatch and service commands |
| `slurm.py`, `warewulf.py`, `spack.py` | Independent Python clients |
| `clients.py` | Shared client factories and credential resolution |
| `config.py`, `config.example.ini` | Client settings and runtime paths |
| `setup_<service>.py` | Host setup and verification |
| [README.python-environments.md](README.python-environments.md) | Development and service Python environments |
| [spack_server/](spack_server/README.md) | Spack gateway and host configuration |

```bash
python -m pip install '.[dev,spack-api]' httpx
python -m pytest hpc_pilot/api/tests -q
python -m pytest tests/api -q
```

Tests use temporary files and mock services, not a live cluster. After installation,
`hpc-pilot-api` is equivalent to `python -m hpc_pilot.api`. Commands return JSON;
exit codes are `0` for success, `1` for service/config errors, and `2` for usage errors.
Agent integrations should use the central dispatcher for permissions and auditing.
