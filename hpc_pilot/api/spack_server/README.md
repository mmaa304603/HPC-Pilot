# Spack gateway

A FastAPI service for **Spack 0.23.1** discovery and isolated dependency
concretization. It returns dependency graphs, manifests, and lockfiles; it does
not install/remove packages, manage user environments, or submit build jobs.
Clients and agent tools communicate over HTTP and need no local Spack installation.

| Feature | Coverage |
| --- | --- |
| Discovery | Approved profiles, architectures, compilers, providers, packages, and package details |
| Inventory | Installed software, module information, configuration summary |
| Concretization | Queued operations, status/results, cancellation, manifest/lockfile/diagnostic downloads |
| Access control | Bearer tokens, profile grants, viewer/operator roles, operation ownership, artifact permissions |

Prepare a service-accessible Python installation using the
[environment guide](../README.python-environments.md). Configure the shared API
YAML using the [API guide](../README.md#configuration-and-authentication).
Run checkout-relative commands from the repository root.

## Host configuration and setup

Edit `clusters.<name>.spack.server` in your selected API YAML. The adjacent
`spack.client` section supplies the client URL and credential path.

| Setting | What to supply |
| --- | --- |
| `executable`, `spack_version` | Approved Spack installation; currently pinned to 0.23.1 |
| `spack_python` | Service-accessible Python with a prepared Clingo solver |
| `state_dir` | Private writable state, separate from production stores/repositories |
| `store`, `bootstrap_root` | Site store and prepared bootstrap location |
| `profiles` | Approved roots, compiler definitions, targets, constraints, repositories, externals, module policy |
| Limits | Concurrency, queue/per-user limits, runtime, memory, workspace/output size, retention |

A profile is an administrator-approved solver configuration, not an existing
Spack environment. The example `generic-gcc` permits `zlib` and `hdf5`, but its
compiler list is empty. Inspect approved definitions on the service host:

```bash
/opt/spack/bin/spack config get compilers
```

Copy the reviewed list entries into `profiles.generic-gcc.compilers`, matching
paths, operating system, and target to this host. Do not add another `compilers`
wrapper inside that list. The gateway does not discover compilers or bootstrap
Clingo automatically. See [solver preparation](../README.python-environments.md#spack-solver-runtime).

Using the service interpreter prepared in that guide, preview and then install:

```bash
/opt/hpc-pilot/spack-api/bin/python -m hpc_pilot.api.setup_spack \
  --profile generic-gcc

sudo /opt/hpc-pilot/spack-api/bin/python -m hpc_pilot.api.setup_spack \
  --profile generic-gcc --apply
```

Without `--apply`, setup validates the server configuration, paths, and Spack
version. With it, setup creates the `hpc-spack-api` account, installs the service
configuration and systemd unit, starts the service, and verifies discovery.
It records the Python interpreter used for setup; install HPC-Pilot and its
`spack-api` extra there, outside private home directories. Verification is not a
full dependency solve. Applied changes remain if a later setup step fails.

Sudo setup reads the invoking user's selected API YAML. Use `--cluster NAME` for
another cluster and repeat `--profile` to grant multiple profiles. If customized,
pass `HPC_PILOT_HOME` through sudo explicitly. On an existing deployment, preview
may also need sudo to read installed identities; omit `--apply` for that preview.

### Configuration files and credentials

| File | Purpose |
| --- | --- |
| Your selected `api.yaml` | Editable client/server input; initial `principals: []` is valid for setup |
| `/etc/hpc-pilot/spack-api/server.yaml` | Generated service policy and token hashes, restricted to root/service account |
| `~/.hpc-pilot/api/credentials/spack.env` | Default cluster's private client token, mode `0600` |

Setup creates an operator identity for the invoking user, with the requested
profiles, artifact access, and a 30-day token. Existing identities are preserved
on reapply. Repeated setup neither renews expiry nor silently changes profile
grants or token hashes. Keep the matching private credential when reapplying.

For routine changes, edit the selected API YAML and rerun setup with `--apply`.
Token rotation and user removal currently require explicit administrator updates
to installed authentication policy and matching client credentials; there is no
rotation command. Also update any identity listed in the source YAML. Omitting
an identity from the source does not revoke an installed user.

## Discovery and concretization

Run clients as your regular user:

```bash
python -m hpc_pilot.api spack capabilities
python -m hpc_pilot.api spack profiles
python -m hpc_pilot.api spack compilers --profile generic-gcc
python -m hpc_pilot.api spack packages --profile generic-gcc --query zlib
```

Use a profile returned by `profiles`. Before solving, check
`solver_ready.generic-gcc` in capabilities, compiler definitions, and your token's
operator/profile grants. A ready solver probe does not guarantee every requested
spec can be concretized.

```bash
python -m hpc_pilot.api spack concretize --profile generic-gcc \
  --spec zlib --idempotency-key zlib-request-1

# Replace OPERATION_ID with the ID returned above.
python -m hpc_pilot.api spack operation OPERATION_ID
python -m hpc_pilot.api spack result OPERATION_ID
python -m hpc_pilot.api spack lockfile OPERATION_ID --output spack.lock
```

Poll until `succeeded` before retrieving results/artifacts. States are `queued`,
`running`, `succeeded`, `failed`, `cancelled`, and `expired`. To wait in the client,
append `--wait --deadline 600` to `concretize`. A polling timeout does not cancel
server work; cancel pending work explicitly:

```bash
python -m hpc_pilot.api spack cancel OPERATION_ID
```

An idempotency key is a request identifier, not a password. Reuse the same key and
request after uncertain delivery to retrieve the retained operation. Changed
input with the same key returns `409`; use a new key for a new run. The CLI
generates a key if omitted. Restart marks pending work failed as `interrupted`;
a new run needs a new key. Downloads verify SHA-256 and refuse to overwrite files.

## Design and HTTP API

The gateway runs Spack with fixed command arguments, a clean environment, and
private workspaces under administrator-approved profiles. Runtime bootstrapping
is disabled. The systemd service restricts filesystem writes; process limits bound
runtime, memory, output, and workspace usage. Use a filesystem quota for a hard
total storage limit, and only one service process per state directory.

Tokens are stored as hashes on the server. Operations belong to their submitting
identity and require profile access. Artifact permission is separate because
manifests/lockfiles can contain internal paths. Errors expose safe diagnostics
and request IDs rather than arbitrary backend output.

All endpoints use `/v1/spack`. Only `/health` is unauthenticated; the rest require
`Authorization: Bearer ...`. OpenAPI is at `/v1/spack/openapi.json`.

| Method | Path suffix |
| --- | --- |
| GET | `/health`, `/capabilities`, `/profiles`, `/openapi.json` |
| GET | `/architectures`, `/compilers`, `/providers` |
| GET | `/packages`, `/packages/{name}`, `/installations`, `/modules`, `/configuration-summary` |
| POST | `/concretizations` |
| GET | `/operations/{id}`, `/operations/{id}/result`, `/operations/{id}/artifacts/{kind}` |
| DELETE | `/operations/{id}` |

Concretization requires an operator token and `Idempotency-Key`; the body supplies
`profile_id`, `root_specs` (up to eight), `unify` (`true`, `false`, `when_possible`),
and `reuse` (`site_default`, `fresh`). Accepted work returns `202` and an operation
ID. Artifact kinds are `manifest`, `lockfile`, and `diagnostics`.

## Service management

```bash
systemctl status hpc-pilot-spack-api --no-pager -l
journalctl -u hpc-pilot-spack-api --since "10 minutes ago" --no-pager -l
curl http://127.0.0.1:8765/v1/spack/health
python -m hpc_pilot.api spack capabilities
```

`health` confirms that the server responds; `capabilities` checks authenticated
access and reports solver readiness. Old journal errors remain after repairs;
check timestamps and current status.

| Change | Action |
| --- | --- |
| Client URL/timeout/credential path | Edit selected YAML; next client call reads it |
| Server profiles, paths, or limits | Rerun `setup_spack --profile ... --apply` |
| Installed server code or prepared solver | Update the correct environment, then restart the service |
| Approved repository contents | Restart to refresh profile revisions |

```bash
sudo systemctl restart hpc-pilot-spack-api
```

See [updating installed code](../README.python-environments.md#updating-installed-code).
Restart interrupts pending operations; choose an appropriate maintenance time.

### Foreground debugging

`python -m hpc_pilot.api spack ...` is the client. The separate module
`hpc_pilot.api.spack_server` starts a server. Stop the managed instance before
using its port/state, then run as the service account:

```bash
sudo systemctl stop hpc-pilot-spack-api
sudo -u hpc-spack-api /opt/hpc-pilot/spack-api/bin/python \
  -m hpc_pilot.api.spack_server \
  --config /etc/hpc-pilot/spack-api/server.yaml --port 8765
```

After Ctrl+C, run `sudo systemctl start hpc-pilot-spack-api`. Foreground execution
lacks systemd restrictions. The server's internal `--config` reads the generated
service file; client commands use the YAML selected by `config use`.

## Remote client

On the service host, use localhost directly. On a laptop/workstation, open a
**local** terminal and forward a free local port:

```bash
ssh -N -o ExitOnForwardFailure=yes \
  -L 127.0.0.1:18765:127.0.0.1:8765 user@headnode
```

Keep it open. Set your local `spack.client.url` to `127.0.0.1:18765`, or test with:

```bash
python -m hpc_pilot.api spack --url 127.0.0.1:18765 capabilities
```

Provision your private token on the client with mode `0600`; SSH authentication
does not replace API authentication. Spack clients permit HTTP only on localhost;
use a site-managed HTTPS endpoint for direct remote access.

## Troubleshooting

| Symptom | Resolution |
| --- | --- |
| Empty `principals` / permission denied on service YAML | Use client commands as yourself. Start the server with its generated configuration as the service account |
| Connection refused / address already in use | Check service status, URL, tunnel location, and port; do not start a second server against the same state |
| HTTP 401 | Provision or renew the correct bearer token; rerunning setup does not renew expiry |
| HTTP 403 / profile or operation 404 | Check operator role, profile/root grants, operation ownership, and artifact permission |
| `solver_unavailable` (503) | Check `spack_python`, Clingo under the service's clean environment, repository access, and limits; restart after repair |
| Empty compiler list / solve failure | Populate approved compiler definitions and align profile constraints, then reapply setup |
| `idempotency_conflict` (409) | Use the original input with that key, or a new key for a new request |
| Discovery timeout | Cold repository indexing can take minutes; adjust server `timeout_seconds` and client `--timeout` |
| `Existing identity requires its matching private credential` | Restore the matching token or perform explicit administrator rotation; setup refuses silent replacement |
| Unit/import failure after update | Inspect `systemctl cat hpc-pilot-spack-api`; verify the service user's access to the installed interpreter/packages, update setup code, and reapply |

For slow discovery, for example:
`python -m hpc_pilot.api spack --timeout 600 providers --profile generic-gcc`.
Run the [API tests](../README.md#code-and-tests), then verify a real solve with
the site's approved compiler/profile before relying on concretization results.
