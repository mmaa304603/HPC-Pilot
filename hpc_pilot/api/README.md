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
Slurm `user` selects the current Linux account; `api_version = auto` discovers
the server's scheduler API. Explicit `SLURM_JWT` values override automatic tokens.

## Warewulf setup and usage

Setup requires Warewulf 4.6.1+ and the compatible setup environment described in
the [environment guide](README.python-environments.md#choose-an-environment).

```bash
sudo "$(python -c 'import sys; print(sys.executable)')" -m hpc_pilot.api.setup_warewulf
python -m hpc_pilot.api warewulf nodes
python -m hpc_pilot.api warewulf profiles
python -m hpc_pilot.api warewulf images
python -m hpc_pilot.api warewulf overlays
```

Setup enables the existing
listener's localhost API, creates/reuses the configured API account and password,
restarts `warewulfd`, and saves the listener URL. Restarting briefly interrupts
provisioning requests. The API account is separate from your Linux login.
Append an identifier to inspect one resource.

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
| `config.py`, `config.example.ini` | Client settings and runtime paths |
| `setup_<service>.py` | Host setup and verification |
| [README.python-environments.md](README.python-environments.md) | Development and service Python environments |
| [spack_server/](spack_server/README.md) | Spack gateway and host configuration |

```bash
python -m pip install '.[dev,spack-api]' httpx
python -m pytest hpc_pilot/api/tests -q
```

Tests use temporary files and mock services, not a live cluster. After installation,
`hpc-pilot-api` is equivalent to `python -m hpc_pilot.api`. Commands return JSON;
exit codes are `0` for success, `1` for service/config errors, and `2` for usage errors.
Agent integrations should use the central dispatcher for permissions and auditing.
