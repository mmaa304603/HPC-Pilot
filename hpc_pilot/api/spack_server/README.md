# Spack gateway

FastAPI service for **Spack 0.23.1** discovery and isolated concretization.
It resolves dependencies and returns manifests and lockfiles; it does not install
packages or submit build jobs. Client commands do not require local Spack.

Prepare the runtime using the [Python environment guide](../README.python-environments.md).
The commands here use its service installation path. For shared client settings,
see the [API README](../README.md#configuration-and-authentication).
Run checkout-relative commands from the repository root.

## Which command should I use?

| Task | Where to run it | Command or section |
| --- | --- | --- |
| Query an already running server | Service host, as your regular user | `python -m hpc_pilot.api spack capabilities` |
| Install or repair the managed service | Service host, using sudo | [Host setup](#host-configuration-and-setup) |
| Start, stop, or inspect the service | Service host | [Service management](#service-management) |
| Access the service from a laptop | Local laptop terminal | [Remote client](#remote-client) |
| Run the server in a terminal for debugging | Service host, as the service account | [Foreground debugging](#foreground-debugging) |

`python -m hpc_pilot.api.spack_server` starts another server process. Normal client
use goes through `python -m hpc_pilot.api spack ...` instead.

## Host configuration and setup

Copy [server.example.yaml](server.example.yaml) to `server.yaml` in this directory
if you have not already prepared a site configuration. Review the paths and
profile before installing. `generic-gcc` is an example profile name.

| Setting | Configure |
| --- | --- |
| `executable`, `spack_version` | The approved Spack 0.23.1 installation |
| `spack_python` | Prepared solver interpreter from the [environment guide](../README.python-environments.md#spack-solver-runtime) |
| `state_dir` | Private writable service state, separate from production stores and repositories |
| `store`, `bootstrap_root` | Site store and prepared bootstrap location; automatic bootstrapping is disabled |
| `profiles` | Approved roots, compiler definitions, targets, constraints, repositories, externals, and modules |
| Resource limits | Concurrency, runtime, memory, workspace size, output size, and retention |

The example has `compilers: []`; an administrator must supply the site's approved
compiler definitions for concretization. A running server and working discovery
endpoints do not establish that a profile is ready to solve dependencies.
Inspect the site's existing definitions on the service host:

```bash
/opt/spack/bin/spack config get compilers
```

Copy the reviewed compiler list into `profiles.generic-gcc.compilers` in the
server configuration, matching compiler paths, operating system, and target to
this host. Copy the list entries, not another top-level `compilers` mapping. If
Spack has no definitions, have the administrator configure the toolchain first;
the gateway does not run compiler discovery automatically. Restart after updating
the installed configuration, then check the API's `compilers` endpoint.

Validate the setup input, then install from your regular account using sudo:

```bash
/opt/hpc-pilot/spack-api/bin/python -m hpc_pilot.api.setup_spack \
  --server-config hpc_pilot/api/spack_server/server.yaml --profile generic-gcc

sudo /opt/hpc-pilot/spack-api/bin/python -m hpc_pilot.api.setup_spack \
  --server-config hpc_pilot/api/spack_server/server.yaml --profile generic-gcc --apply
```

Without `--apply`, setup validates configuration and the Spack version; it does
not install or start the service. With `--apply`, it creates the `hpc-spack-api`
account, installs the configuration and systemd unit, starts the service, and
verifies discovery. The port comes from the client's `[spack]` URL (default
`127.0.0.1:8765`). A failed setup can leave applied changes in place.

### Configuration files and credentials

| File | Purpose and access |
| --- | --- |
| Checkout `spack_server/server.yaml` | Setup input; the example has `principals: []` and cannot directly start an authenticated server |
| `/etc/hpc-pilot/spack-api/server.yaml` | Installed configuration with identities and token hashes; readable by root and the service account |
| `~/.hpc-pilot/api/credentials/spack.env` | Invoking user's private plaintext client token, saved with mode `0600` |
| `~/.hpc-pilot/api/config.ini` | Client URL and options; no credentials |

Setup adds the invoking user's identity to the installed configuration without
modifying the input YAML. It grants the requested profiles and an operator token
with a 30-day lifetime. A principal is the server's record of an identity, its
token hash, expiry, role, and profile/artifact permissions.

For subsequent setup runs, preserve the installed identities by using:

```bash
sudo /opt/hpc-pilot/spack-api/bin/python -m hpc_pilot.api.setup_spack \
  --server-config /etc/hpc-pilot/spack-api/server.yaml \
  --profile generic-gcc --apply
```

Use the profiles already granted to your identity; repeat `--profile` for multiple
grants. Changing grants or rotating tokens requires an administrator to update
the installed policy and corresponding client credential, then restart the
service. Keep the installed configuration restricted to its service account.

## Service management

On the service host:

```bash
systemctl status hpc-pilot-spack-api --no-pager -l
journalctl -u hpc-pilot-spack-api --since "10 minutes ago" --no-pager -l
curl http://127.0.0.1:8765/v1/spack/health
python -m hpc_pilot.api spack capabilities
```

The health endpoint returns `{"status":"ok"}` without a token. Use `capabilities`
to check authenticated access and solver readiness. Journal entries are historical:
old errors remain after a repair. Check timestamps and current service status;
`--no-pager -l` shows complete lines.

```bash
sudo systemctl restart hpc-pilot-spack-api
sudo systemctl stop hpc-pilot-spack-api
sudo systemctl start hpc-pilot-spack-api
```

Choose the management action you need. After changing the installed YAML or
approved repository/profile content, restart the service to reload it and refresh
profile revisions. For code or setup updates, follow the
[environment guide](../README.python-environments.md#updating-installed-code).

### Foreground debugging

The installed configuration and state belong to the service deployment. A normal
user opening `/etc/hpc-pilot/spack-api/server.yaml` can receive `PermissionError`.
Run a foreground diagnostic as the service account, after stopping the managed
instance so it releases the port and state-directory lock:

```bash
sudo systemctl stop hpc-pilot-spack-api
sudo -u hpc-spack-api /opt/hpc-pilot/spack-api/bin/python \
  -m hpc_pilot.api.spack_server \
  --config /etc/hpc-pilot/spack-api/server.yaml --port 8765
```

After Ctrl+C, restore the service with `sudo systemctl start hpc-pilot-spack-api`.
Foreground runs lack systemd's filesystem, network, and resource restrictions.
For independent development, prepare a separate configuration with a valid
principal, a private state directory you own, and an unused port. Do not use the
empty setup template directly or share the managed service's state directory.

## Remote client

**On the service host, no tunnel is needed.** Its local API already occupies
`127.0.0.1:8765`. An SSH tunnel started there with the same local port will fail
with `Address already in use`.

**On your laptop or workstation**, open a local terminal, not a shell already
connected to the headnode. Replace `user@gateway` with your SSH account and the
service host's reachable hostname or IP address:

```bash
ssh -N -o ExitOnForwardFailure=yes \
  -L 127.0.0.1:8765:127.0.0.1:8765 user@gateway
```

Keep this terminal open; no output is normal. The first address/port listens on
your laptop; the second reaches the API from the remote host. In another local
terminal, test `curl http://127.0.0.1:8765/v1/spack/health`.

If port 8765 is already occupied **on your laptop**, choose a different local port:

```bash
ssh -N -o ExitOnForwardFailure=yes \
  -L 127.0.0.1:18765:127.0.0.1:8765 user@gateway
```

Then use `127.0.0.1:18765` in the local client's `[spack]` URL or pass
`python -m hpc_pilot.api spack --url 127.0.0.1:18765 capabilities`.
The remote service stays on port 8765.

A tunnel provides connectivity, not API authentication. Obtain your private token
from the administrator, or securely copy your own provisioned `spack.env` to the
local credential path with mode `0600`. Alternatively set `SPACK_API_TOKEN` in
your local environment. Do not put tokens in the INI or command arguments. Remote
HTTPS endpoints are also supported when configured by the site.

## Discovery and concretization

Run these as your regular client user, on the host or through a tunnel:

```bash
python -m hpc_pilot.api spack capabilities
python -m hpc_pilot.api spack profiles
python -m hpc_pilot.api spack compilers --profile generic-gcc
python -m hpc_pilot.api spack packages --profile generic-gcc --query zlib
```

Before concretization, check that `solver_ready.generic-gcc` is `true`, your token
has the operator role and access to that profile, and the profile has an approved
compiler matching its constraints. Prepare the solver using the
[environment guide](../README.python-environments.md#spack-solver-runtime).
Readiness is checked at startup, so restart after preparing the solver.

```bash
python -m hpc_pilot.api spack concretize --profile generic-gcc \
  --spec zlib --idempotency-key zlib-request-1
```

The client reads your existing token from `SPACK_API_TOKEN` or its private
credential file. You do not supply a separate operator password. The
`--idempotency-key` is a request identifier you choose, not a secret. Reuse it
when retrying the same request to retrieve the same retained operation; a changed
request with the same key returns `409`. Use a new key for a new run. If omitted,
the CLI generates one automatically.

An accepted request returns an operation ID. Replace `OPERATION_ID` below:

```bash
python -m hpc_pilot.api spack operation OPERATION_ID
python -m hpc_pilot.api spack result OPERATION_ID
python -m hpc_pilot.api spack lockfile OPERATION_ID --output spack.lock
python -m hpc_pilot.api spack cancel OPERATION_ID
```

Fetch results and the lockfile after success; cancel only pending work. Downloads
verify SHA-256 and refuse to overwrite files. You can append `--wait --deadline 600`
to `concretize` to wait for completion. A client polling timeout does not cancel
server work. Use `spack --help` through the API CLI for all commands.

## Troubleshooting

| Symptom | What to check |
| --- | --- |
| `principals` list is empty | The setup input was used to launch the server. Use the managed service and installed configuration. |
| Permission denied on installed YAML/state | Use client commands as yourself; foreground server debugging requires the service account. |
| Address already in use | Check for a running service or tunnel. Do not start a second server on the same port. For tunnels, check the machine where SSH was launched. |
| Connection refused | Service status, configured URL, and whether the local SSH tunnel is still open. |
| HTTP 401 | Missing, invalid, or expired client token. SSH login alone does not authenticate API requests. |
| HTTP 403 | Operator role, permitted package roots, or artifact permission. |
| HTTP 404 for a profile/operation | Profile grants, operation ownership, and the requested identifier. |
| `solver_unavailable` (503) | The profile's solver probe failed. This is not an idempotency-key error; check the prepared solver and service logs, then restart. |
| No compilers / later solve failure | The example compiler list is empty. An administrator must populate approved compiler definitions and compatible profile constraints. |
| `idempotency_conflict` (409) | The same key was reused with different request contents. |
| Invalid unit / `WorkingDirectory` is not absolute | Inspect `systemctl cat hpc-pilot-spack-api`; the scalar `WorkingDirectory` value must not have surrounding quotes. Reinstall corrected setup code and rerun setup. |
| Old errors after a repair | Filter the journal by time and check current status. Logs are not cleared by a successful restart. |

Cold repository indexing can take minutes. Tune `timeout_seconds` for the site
(default 120; example 600). For slow discovery, also increase the client timeout:
`python -m hpc_pilot.api spack --timeout 600 providers --profile generic-gcc`.
Use a filesystem quota for a hard total storage limit. Only one service process
may use a state directory.

## HTTP API and operations

All paths start with `/v1/spack`. Only `/health` is unauthenticated; other requests
require `Authorization: Bearer ...`. The schema is at `/v1/spack/openapi.json`.

| Method | Path suffix |
| --- | --- |
| GET | `/health`, `/capabilities`, `/profiles` |
| GET | `/architectures`, `/compilers`, `/providers` |
| GET | `/packages`, `/packages/{name}`, `/installations`, `/modules` |
| GET | `/configuration-summary` |
| POST | `/concretizations` |
| GET | `/operations/{id}`, `/operations/{id}/result` |
| GET | `/operations/{id}/artifacts/{kind}` (`manifest`, `lockfile`, `diagnostics`) |
| DELETE | `/operations/{id}` |

Concretization requires an operator token and `Idempotency-Key`. The body contains
`profile_id`, `root_specs` (up to eight), `unify` (`true`, `false`, `when_possible`),
and `reuse` (`site_default`, `fresh`). Acceptance returns `202` and an operation ID.
A repeated key/request returns the same operation while retained; changed input
returns `409`. Operations are visible only to their owner with profile access.

States are `queued`, `running`, `succeeded`, `failed`, `cancelled`, and `expired`.
Restart marks pending work failed with `interrupted`; retry with a new key.
Successful results contain the dependency graph, profile revision, Spack version,
and artifact digests. Artifact access is a separate permission because manifests
and lockfiles can contain internal paths. Diagnostics contain safe error codes
and timing; errors include a request ID for the audit log.

## Verification

Run the [API tests](../README.md#code-and-tests). Before deployment, also verify
real concretization with the site's solver/toolchain and confirm that production
configuration, stores, and module trees remain unchanged.
