# Environment setup for HPC Pilot

This guide covers the shared Python environment and PyPI Hermes setup.

Use one shared Python environment for the whole [HPC Pilot project](../../README.md):
chat, CLI commands, API clients, setup commands, optional Telegram/Discord
support, tests, and the Spack API daemon. The examples use Python 3.14 and the
project-wide path `/opt/hpc-pilot/venv`. You do not need a checkout `.venv` or a
separate virtualenv for each service.

Run checkout-relative commands from the HPC Pilot repository root, where
`pyproject.toml` lives. Run application commands as your regular user; use sudo
only for installation, package updates, and host/service administration.

## Choose an environment

| Path | Purpose | Owner |
| --- | --- | --- |
| `/opt/hpc-pilot/python` | Base Python installation managed by uv | root |
| `/opt/hpc-pilot/venv` | The one virtualenv containing HPC Pilot and its dependencies | root |
| Your HPC-Pilot checkout | Source code used to build, install, and test changes | Your regular user |
| `~/.hpc-pilot` and `~/.hermes` | Per-user configuration, credentials, and Hermes state | Your regular user |

The base Python and virtualenv are two parts of one setup, not two virtualenvs.
The virtualenv's interpreter points to the base installation; both must remain
available. Keeping both under `/opt` allows the `hpc-spack-api` service account to
use them without access to your private home directory. All parent directories,
the resolved interpreter, and installed packages must permit service access.

The Slurm and Warewulf servers remain their native services. This environment
runs HPC Pilot's clients and setup commands for those services, plus the Python
Spack gateway. The systemd unit and Linux account retain their names
`hpc-pilot-spack-api` and `hpc-spack-api`; only the Python environment has a
project-wide name.

If you already use `/opt/hpc-pilot/spack-api`, it can serve the whole project too;
its name does not limit its use. To adopt the path used in this guide, follow
[Migrating existing environments](#migrating-existing-environments). Do not move
or rename a virtualenv: installed scripts contain absolute interpreter paths.

## Create the shared environment

These commands assume `uv` is installed and available on your regular user's
PATH. Check that first:

```bash
command -v uv
uv --version
```

For a fresh installation, create the environment once:

```bash
sudo env UV_PYTHON_INSTALL_DIR=/opt/hpc-pilot/python \
  "$(command -v uv)" venv --managed-python --python 3.14 \
  /opt/hpc-pilot/venv
```

This selects a uv-managed Python 3.14 under `/opt/hpc-pilot/python`, downloads it
if needed, and creates `/opt/hpc-pilot/venv`. `UV_PYTHON_INSTALL_DIR` controls
where uv stores the base Python; it avoids a dependency on Python under your
home or root's home. See uv's [environment variable reference](https://docs.astral.sh/uv/reference/environment/#uv_python_install_dir).
The command replaces the generic `python -m venv` step; do not run both.
If this virtualenv already exists and works, skip creation and proceed to
installation or updates. Changing the Python minor version requires planning a
replacement and updating its consumers, not recreating a live service environment.

Verify before installing packages:

```bash
/opt/hpc-pilot/venv/bin/python -c \
  'import sys; print(sys.executable); print(sys.version); print(sys.prefix); print(sys.base_prefix)'
namei -l /opt/hpc-pilot/venv/bin/python
```

Expect an executable and prefix under `/opt/hpc-pilot/venv`, version `3.14.x`,
and a base prefix under `/opt/hpc-pilot/python`. An executable of
`/usr/bin/python` means you selected the OS interpreter instead.

HPC Pilot declares Python 3.11 or newer; these instructions select 3.14
explicitly. Package installation alone does not establish compatibility of the
pinned Spack release and Clingo with Python 3.14. Verify the solver separately
before relying on concretization, as described below.

## Install HPC Pilot

`pyproject.toml` pins `hermes-agent==0.19.0`. Installing HPC Pilot resolves
its dependencies from PyPI and installs Hermes into the same virtualenv.
Use the project installation commands below to retain this version pin.

From the repository root, remove generated packaging output and install a
non-editable copy into the shared environment:

```bash
rm -rf -- build hpc_pilot.egg-info
sudo "$(command -v uv)" pip install \
  --python /opt/hpc-pilot/venv/bin/python '.[spack-api]'
```

`build` and `hpc_pilot.egg-info` are generated files, not the source checkout.
Cleaning them prevents removed modules from being bundled into a new wheel.
The `spack-api` extra adds the daemon's dependencies to the full HPC Pilot
installation; it does not restrict the environment to Spack.

Verify the installed copy from outside the checkout:

```bash
(cd / && /opt/hpc-pilot/venv/bin/python -c \
  'import hpc_pilot.agent, hpc_pilot.api.spack_server.app, uvicorn; print("Imports OK")')
```

For optional Telegram and Discord support, install their dependencies into the
same environment from the repository root:

```bash
rm -rf -- build hpc_pilot.egg-info
sudo "$(command -v uv)" pip install \
  --python /opt/hpc-pilot/venv/bin/python '.[spack-api,gateway]'
```

The non-editable installation lets the daemon use installed code without reading
your checkout. Editing source files does not update that copy; follow
[Updating installed code](#updating-installed-code) after making changes.

## Daily use and Hermes registration

Activate the shared environment in each new shell where you want to use HPC Pilot:

```bash
source /opt/hpc-pilot/venv/bin/activate
hash -r
python -c 'import sys; print(sys.executable); print(sys.version); print(sys.prefix)'
command -v hpc-pilot
command -v hermes
hermes --version
```

Python, HPC Pilot, and Hermes should resolve inside `/opt/hpc-pilot/venv`,
and Hermes should report version 0.19.0. Keep the virtualenv first on PATH.
Activation changes only the current shell; it does not install packages or configure systemd.
To leave the environment, run `deactivate`.

For first-time application configuration, run `hpc-pilot setup` and follow the
[project quick start](../../README.md#quick-start) to select your API YAML and
configure a model provider. Existing users keep their configuration and credentials.
Register the Hermes plugin as your regular user after installation or any change
of environment path or Python minor version:

```bash
/opt/hpc-pilot/venv/bin/hpc-pilot setup-hermes
/opt/hpc-pilot/venv/bin/hermes plugins enable hpc-pilot --no-allow-tool-override
readlink -f ~/.hermes/plugins/hpc-pilot
```

The link should point into
`/opt/hpc-pilot/venv/lib/python3.14/site-packages/hpc_pilot/hermes_plugin`.
Do not use sudo for `setup-hermes`: the plugin belongs to the user running chat.
A stale link into a deleted environment causes `Unknown toolsets: hpc`.
Rerun this command and restart chat to repair it.

After configuration, launch normally:

```bash
hpc-pilot
python -m hpc_pilot.api spack capabilities
```

Without activation, use `/opt/hpc-pilot/venv/bin/hpc-pilot` or
`/opt/hpc-pilot/venv/bin/python` directly. Each user keeps their own credentials
and Hermes registration; sharing Python packages does not share Linux permissions.

## Tests in the same environment

To install development tools and the API test dependency, run from the repository root:

```bash
rm -rf -- build hpc_pilot.egg-info
sudo "$(command -v uv)" pip install \
  --python /opt/hpc-pilot/venv/bin/python '.[dev,spack-api]' httpx
/opt/hpc-pilot/venv/bin/python -m pytest hpc_pilot/api/tests -q
```

Run tests as your regular user. No second virtualenv is required. Package changes
affect the application, tests, and daemon together; coordinate updates with
service use. Tests run from the checkout can import local source, so also run
the installed-copy checks outside the checkout after reinstalling.

## Spack solver runtime

Use the same environment for the Spack solver. Spack chooses its interpreter
from `clusters.<name>.spack.server.spack_python` in your selected API YAML;
activating a shell environment does not change that setting.

Install Clingo into the shared environment:

```bash
sudo "$(command -v uv)" pip install \
  --python /opt/hpc-pilot/venv/bin/python 'clingo==5.8.0'
```

Clingo 5.8.0 previously passed the gateway's readiness check with Python 3.13.
For Python 3.14, verify that a compatible build installs and that the pinned
Spack 0.23.1 works with it. If either fails, resolve that compatibility before
starting production solves; a successful HPC Pilot import is not a solver test.

Set the following value in the `clusters.<name>.spack.server` section of your
selected source YAML:

```yaml
spack_python: /opt/hpc-pilot/venv/bin/python
```

Configure the approved compiler profile, repositories, store, and other settings
using the [Spack gateway guide](spack_server/README.md#host-configuration-and-setup).
Invoke its setup commands with `/opt/hpc-pilot/venv/bin/python`. Setup records
that interpreter in the systemd unit, creates the service account, generates
service configuration, and checks imports as that account. Environment creation
and package installation alone do not configure or start the service.

After setup creates the account, check imports outside the checkout under the
clean environment used for solver execution:

```bash
(cd / && sudo -u hpc-spack-api env -i PATH=/usr/bin:/bin PYTHONNOUSERSITE=1 \
  /opt/hpc-pilot/venv/bin/python -c \
  'import hpc_pilot.api.spack_server.app, uvicorn, clingo; print(clingo.__version__)')
/opt/hpc-pilot/venv/bin/python -m hpc_pilot.api spack capabilities
```

Runtime bootstrapping is disabled. A successful Clingo import in your login
shell does not prove service access. Check `solver_ready` in capabilities and
perform a concretization using your site's approved compiler profile. Readiness
alone does not prove a full dependency solve. See the
[concretization guide](spack_server/README.md#discovery-and-concretization).

## Why sudo can select the wrong Python

Sudo normally uses a different PATH from your activated shell. Always specify
`/opt/hpc-pilot/venv/bin/python` for administrative Python commands and pass it
through `--python` when installing with uv. Leave the OS Python and sudo PATH
settings unchanged. Systemd uses its configured absolute interpreter path and
does not need activation; `activate` is a shell script, not a Python executable.

Check interpreter selection and the service unit:

```bash
python -c 'import sys; print(sys.executable); print(sys.version); print(sys.prefix)'
sudo /opt/hpc-pilot/venv/bin/python --version
namei -l /opt/hpc-pilot/venv/bin/python
systemctl cat hpc-pilot-spack-api
```

The unit's `ExecStart` should use `/opt/hpc-pilot/venv/bin/python` after setup.
If it names an old environment, rerun setup with the new interpreter; restarting
the old unit alone will not change its interpreter.

## Updating installed code

From the updated HPC Pilot repository root, clean packaging output and reinstall:

```bash
rm -rf -- build hpc_pilot.egg-info
sudo "$(command -v uv)" pip install \
  --python /opt/hpc-pilot/venv/bin/python \
  --reinstall-package hpc-pilot '.[spack-api]'
```

Include the extras you use, such as `.[spack-api,gateway,dev]`, to keep their
requirements checked too. `uv pip install` does not remove already installed
optional packages just because their extras are omitted. Clingo remains a
separately installed solver dependency.

Verify the installed version from outside the checkout:

```bash
(cd / && /opt/hpc-pilot/venv/bin/python -c \
  'import hpc_pilot.agent; import hpc_pilot.tools.warewulf as w; print(w.__file__); print(w.hpc_warewulf_capabilities.__name__)')
(cd / && /opt/hpc-pilot/venv/bin/python -m hpc_pilot.api slurm --help)
```

The module path should be under `/opt/hpc-pilot/venv/lib/python3.14/site-packages`.
The Slurm help includes `capabilities`, `diag`, and `accounting`. An
`invalid choice` error for these commands means the loaded client is outdated;
it occurs before contacting Slurm.

An import error naming `hpc_pilot/tools/warewulf/__init__.py` instead of the
current `hpc_pilot/tools/warewulf.py` indicates an obsolete package. Old
`build/lib` contents can enter a new wheel after source files were removed.
Use the clean-and-reinstall commands above rather than editing `site-packages`.
If Warewulf setup reports `No module named 'crypt'`, refresh installed code in
the same way: current setup uses the project's `bcrypt` dependency.

Restart chat or other long-running HPC Pilot processes to load updated code.
If the Spack gateway is running, choose a maintenance time for package changes
and restart it after verification; restarting interrupts pending operations:

```bash
sudo systemctl restart hpc-pilot-spack-api
/opt/hpc-pilot/venv/bin/python -m hpc_pilot.api spack capabilities
```

Changes to setup, server YAML, or interpreter paths require rerunning Spack setup
with the selected YAML and `--apply` to regenerate the service configuration.
Refreshing client code alone does not require restarting `slurmctld`,
`slurmrestd`, or Warewulf.

## Migrating existing environments

For an existing `/opt/hpc-pilot/spack-api` environment and checkout `.venv`,
use this sequence to adopt `/opt/hpc-pilot/venv`. A replacement temporarily
coexists with the old environment so you can verify it before removing anything.
Do not rename the old virtualenv or delete its base Python.

1. Record the old environment's packages and service interpreter:

   ```bash
   uv pip freeze --python /opt/hpc-pilot/spack-api/bin/python > old-environment-packages.txt
   systemctl cat hpc-pilot-spack-api
   ```

   Keep the package list as a reference for extra dependencies; an old editable
   checkout entry should not be blindly reinstalled into the shared environment.
   If no Spack unit exists yet, skip the service migration checks below and follow
   the gateway guide when you are ready to configure it.

2. Follow creation and installation above for `/opt/hpc-pilot/venv`. An existing
   compatible base Python under `/opt/hpc-pilot/python` can be reused. Install
   the extras you use and Clingo if you run the solver. Verify installed imports
   from outside the checkout before switching users or services.

3. Activate the replacement and repair your Hermes plugin registration:

   ```bash
   source /opt/hpc-pilot/venv/bin/activate
   /opt/hpc-pilot/venv/bin/hpc-pilot setup-hermes
   /opt/hpc-pilot/venv/bin/python -m hpc_pilot.api config path
   ```

   Existing configuration stays in your home directory. Update the selected
   YAML's `spack_python` to `/opt/hpc-pilot/venv/bin/python`. Keep a copy of the
   previous YAML before editing it so you can restore it if migration fails.

4. For an existing Spack service, preview setup with the new interpreter, then
   apply during a maintenance window. Use your actual approved profile names
   and `--cluster NAME` if needed; repeat `--profile` for every profile to retain.
   For the guide's `generic-gcc` example:

   ```bash
   /opt/hpc-pilot/venv/bin/python -m hpc_pilot.api.setup_spack --profile generic-gcc
   sudo /opt/hpc-pilot/venv/bin/python -m hpc_pilot.api.setup_spack --profile generic-gcc --apply
   systemctl cat hpc-pilot-spack-api
   sudo /opt/hpc-pilot/venv/bin/python -c \
     'import yaml; print(yaml.safe_load(open("/etc/hpc-pilot/spack-api/server.yaml"))["spack_python"])'
   systemctl status hpc-pilot-spack-api --no-pager -l
   /opt/hpc-pilot/venv/bin/python -m hpc_pilot.api spack capabilities
   ```

   Setup regenerates the unit and server configuration and restarts the service.
   Confirm `ExecStart` and the generated `spack_python` both use the new path,
   then verify solver readiness and concretization. If migration fails, retain
   both environments, restore your source YAML, and rerun setup using the old
   interpreter and original profiles to restore the service. Applied setup
   changes are not automatically rolled back.

5. Update shell startup files, scheduled jobs, editor interpreter settings, and
   any other units or scripts referencing `.venv` or `/opt/hpc-pilot/spack-api`.
   Restart chat and check normal application use. Each chat user must rerun
   `setup-hermes` for their own account. Only after all consumers have switched,
   remove the obsolete virtualenvs from the repository root:

   ```bash
   source /opt/hpc-pilot/venv/bin/activate
   rm -rf -- .venv
   sudo rm -rf -- /opt/hpc-pilot/spack-api
   ```

Keep `/opt/hpc-pilot/python` and `/opt/hpc-pilot/venv`. Never remove
`/opt/hpc-pilot` wholesale: it contains the active environment and base Python.
Keep `~/.hermes` for user settings, sessions, and plugin registration.
