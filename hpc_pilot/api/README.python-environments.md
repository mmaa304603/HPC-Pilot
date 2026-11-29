# Python environments for HPC Pilot APIs

This guide assumes you already have Python 3.13 or newer, either as a standalone
installation or in a virtual environment. It covers installing HPC Pilot into
that environment, service access, sudo, updates, and cleanup. For server
configuration and operation, continue with the
[Spack gateway guide](spack_server/README.md). Run repository commands below from
the HPC Pilot repository root, not from `hpc_pilot/api`.

## Choose an environment

Select your existing interpreter. If using a virtualenv, activate it; otherwise
ensure `python` resolves to your intended installation (use `python3` instead
where appropriate). Check before installing packages:

```bash
python -c 'import sys; print(sys.executable); print(sys.version); print(sys.prefix)'
```

You do not need another environment just to use the API. These are example
locations for separating development from an installed service:

| Use | Recommended location | Owner |
| --- | --- | --- |
| Development and editable code | `.venv` in your checkout | Your regular user |
| Installed Spack API and optionally HPC Pilot | `/opt/hpc-pilot/spack-api` | root; readable/executable by the service account |
| Existing Python supporting the service environment | Any service-accessible installation outside private homes | root; readable/executable by the service account |

The examples below use your selected Python 3.13+ interpreter. Compatibility with
the pinned Spack and Clingo versions still needs verification, especially with
newer Python releases. Warewulf setup uses the `bcrypt` package, included in
HPC Pilot's dependencies, and supports Python 3.13+ without the removed `crypt`
module. Existing environments need updated setup code and this dependency:

```bash
sudo "$(command -v uv)" pip install \
  --python /opt/hpc-pilot/spack-api/bin/python 'bcrypt>=4.0'
```

If setup still reports `No module named 'crypt'`, it is importing older code;
follow [Updating installed code](#updating-installed-code).

Spack itself uses the interpreter selected by `spack_python` in its server YAML.
That interpreter must support the pinned Spack release and have Clingo available.
It is independent of the interpreter running the API; changing one does not
change the other.

## Development installation

These examples assume `uv` is installed and available on your PATH. Install into
your selected, writable development environment:

```bash
uv pip install --python "$(python -c 'import sys; print(sys.executable)')" \
  -e '.[dev,spack-api]' httpx
python -m pytest hpc_pilot/api/tests -q
```

The editable installation follows changes in your checkout. Use this environment
for development and client commands. A daemon running as another Linux user may
not be able to access your checkout or the Python behind this virtualenv.
If your standalone installation is shared, externally managed, or not writable,
create a development virtualenv from that existing Python first:

```bash
python -m venv .venv
source .venv/bin/activate
```

Then run the installation commands above. Skip creation if you already have the
environment you want to use.

## Service installation

Use an existing service-accessible environment for the daemon. Both its base
Python and any virtualenv must be outside private home directories.
A virtualenv under `/opt` still fails if its `bin/python` points into an
inaccessible `~/.local/share/uv` directory. All parent directories, the resolved
interpreter, and installed packages must be accessible to `hpc-spack-api`.

The remaining examples use `/opt/hpc-pilot/spack-api/bin/python`. Replace that
path with your actual service interpreter if you use a different location.
If you already have a suitable environment, skip environment creation and
install the package below. If you want a separate service virtualenv, create it
from an existing, service-accessible Python 3.13+ installation:

```bash
sudo /path/to/service-accessible/python3 -m venv /opt/hpc-pilot/spack-api
```

Replace `/path/to/service-accessible/python3` with the actual interpreter path.
Creating a virtualenv does not relocate its underlying Python; choosing a base
inside a private home still leaves the service unable to access it.

Install a non-editable copy of HPC Pilot from your checkout:

```bash
sudo "$(command -v uv)" pip install \
  --python /opt/hpc-pilot/spack-api/bin/python '.[spack-api]'
```

Keep the service installation root-owned. Follow the [server setup instructions](spack_server/README.md#host-configuration-and-setup)
next, invoking setup with `/opt/hpc-pilot/spack-api/bin/python`; setup records
that exact interpreter in the systemd unit and checks imports as the service user.

You can use this same environment for HPC Pilot and API client commands. For the
example virtualenv:

```bash
source /opt/hpc-pilot/spack-api/bin/activate
hpc-pilot
```

Once activated, ordinary API commands can use `python`; an absolute path is only
needed to select an environment explicitly, particularly with sudo or systemd.
For a standalone installation there is no activation script: put its `bin` on
your PATH or use its interpreter and commands by absolute path.

Run the app and client commands as your regular user. Their configuration and
credentials remain in your home directory. Sharing an environment does not share
Linux permissions: the daemon still runs as `hpc-spack-api`. Package updates
require sudo and affect both the app and the service. A separate development
environment lets you test changes before installing them into the service.

When switching environments, register the HPC tools with Hermes again as your
regular user (without sudo):

```bash
/opt/hpc-pilot/spack-api/bin/hpc-pilot setup-hermes
```

This updates `~/.hermes/plugins/hpc-pilot` to the current installed plugin. If it
still links into a deleted environment, chat can report `Unknown toolsets: hpc`.
Restart HPC Pilot after repairing the link. API client commands do not use this
Hermes plugin.

## Spack solver runtime

The gateway runs Spack with a clean environment, including
`PYTHONNOUSERSITE=1`; runtime bootstrapping is disabled. A successful Clingo import
in your login shell does not prove that the service can import it. Check the
interpreter named by the installed YAML's `spack_python` under those conditions.

The solver can use the same Python 3.13+ environment as the API. Install Clingo
there; this version passed the gateway's readiness check with Python 3.13:

```bash
sudo "$(command -v uv)" pip install \
  --python /opt/hpc-pilot/spack-api/bin/python 'clingo==5.8.0'
```

For newer Python versions, verify that a compatible Clingo build is available.
Readiness alone does not verify a full dependency solve; test concretization with
your site's compiler profile. Sharing the environment means package updates
affect the app, API, and solver together. If you prefer separate environments,
both can still use the same existing Python installation.

As an administrator, set `clusters.<name>.spack.server.spack_python` in the
shared API YAML to the environment where you installed Clingo, then rerun Spack
setup with that YAML and `--apply` to regenerate its service configuration:

```yaml
spack_python: /opt/hpc-pilot/spack-api/bin/python
```

After the service account exists, verify and reload:

```bash
(cd / && sudo -u hpc-spack-api env -i PATH=/usr/bin:/bin PYTHONNOUSERSITE=1 \
  /opt/hpc-pilot/spack-api/bin/python -c 'import clingo; print(clingo.__version__)')
sudo systemctl restart hpc-pilot-spack-api
python -m hpc_pilot.api spack capabilities
```

The profile's `solver_ready` should now be true. If it remains false, inspect
service logs and check repository/configuration access and execution limits too;
the readiness probe runs through Spack, not just a bare Clingo import. Compiler
definitions and profile constraints are separate prerequisites covered by the
[concretization guide](spack_server/README.md#discovery-and-concretization).

## Why sudo can select the wrong Python

Activation changes your shell's PATH. Sudo normally uses a different PATH, so
`python` may select your environment while `sudo python` selects another
installation. Use the desired interpreter's absolute path with sudo.
Leave the operating system's Python and sudo PATH settings unchanged.

`activate` is a shell script to source, not a Python executable. Systemd does not
need activation; its `ExecStart` should point directly to the installed Python.

Check interpreter selection and path access:

```bash
python -c 'import sys; print(sys.executable); print(sys.version); print(sys.prefix)'
sudo /opt/hpc-pilot/spack-api/bin/python --version
namei -l /opt/hpc-pilot/spack-api/bin/python
systemctl cat hpc-pilot-spack-api
```

After setup creates the account, check imports from outside the checkout:

```bash
(cd / && sudo -u hpc-spack-api /opt/hpc-pilot/spack-api/bin/python \
  -c 'import hpc_pilot.api.spack_server.app, uvicorn; print("Imports OK")')
```

## Updating installed code

Editing the checkout does not update a non-editable installation. This affects
client commands for all three services as well as the Spack daemon. A CLI error
such as `invalid choice: 'capabilities'` or `invalid choice: 'diag'` means the
loaded CLI does not recognize that command; it occurs before contacting Slurm.

From outside the checkout, inspect the active interpreter, imported CLI module,
and available commands:

```bash
(cd / && python -c 'import sys; import hpc_pilot.api._cli_slurm as cli; print(sys.executable); print(cli.__file__)')
(cd / && python -m hpc_pilot.api slurm --help)
```

A path under `site-packages` identifies the installed copy. Commands run inside
the checkout can import local source even with the same virtualenv active, so a
successful checkout test does not establish that the installed copy is current.

From the updated HPC Pilot repository root, reinstall into the environment that
the diagnostic command identified. For the root-owned example environment:

```bash
sudo "$(command -v uv)" pip install \
  --python /opt/hpc-pilot/spack-api/bin/python \
  --reinstall-package hpc-pilot '.[spack-api]'
```

Verify from outside the checkout using that exact interpreter:

```bash
(cd / && /opt/hpc-pilot/spack-api/bin/python \
  -m hpc_pilot.api slurm --help)
```

The updated help includes `capabilities`, `diag`, and `accounting`. Client commands
load the new code on their next invocation; fixing an outdated CLI does not require
rerunning Slurm setup or restarting `slurmctld` or `slurmrestd`.

To load updated Spack server code into an already running gateway, restart it at
the appropriate maintenance time:

```bash
sudo systemctl restart hpc-pilot-spack-api
```

If setup or unit generation changed and you want to apply those changes, also
rerun setup with the installed server configuration as described in the server
guide. This is separate from refreshing the client installation.

## Inspecting and removing old environments

Locate virtualenvs by their `pyvenv.cfg` files and inspect each before removal:

```bash
rg --files --hidden --no-ignore -g pyvenv.cfg "$HOME" /opt/hpc-pilot
uv pip list --python /path/to/old-environment/bin/python
uv pip freeze --python /path/to/old-environment/bin/python > old-environment-packages.txt
```

The `/path/to/old-environment` value is a placeholder. Check service units,
scheduled jobs, editor settings, and shell activation scripts for references to
that path. Confirm the replacement works before deleting the old environment.
Keep `.venv` if you still use the editable development installation or its tests.

To remove only an obsolete checkout environment, first switch environments, then
run from the repository root:

```bash
source /opt/hpc-pilot/spack-api/bin/activate
rm -rf -- .venv
```

Do not delete `/opt/hpc-pilot` wholesale: it may contain both `spack-api` and a
supporting `python` installation. If an older virtualenv was created directly
at that parent path, inspect its `bin`, `include`, `lib`, `lib64`, and
`pyvenv.cfg` individually before removing those old components. Leave managed
environments such as `~/.hermes` to their owning application, and do not remove
a base Python that another environment still references.
