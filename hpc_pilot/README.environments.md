# Environment setup for HPC Pilot

This guide follows the [project README](../README.md#installation): create
`.venv` in your checkout and install HPC Pilot in editable mode with pip.
Use it for chat, RAG, CLI commands, API clients, setup commands, and tests.
Run checkout-relative commands from the repository root, where `pyproject.toml`
lives. The Spack daemon has additional service-account requirements below.

## Choose an environment

| Path | Purpose | Owner |
| --- | --- | --- |
| `<checkout>/.venv` | Python environment for local HPC Pilot use and development | Your regular user |
| Your HPC-Pilot checkout | Source code used by the editable installation | Your regular user |
| `~/.hpc-pilot` and `~/.hermes` | Per-user configuration, credentials, sessions, and plugins | Your regular user |
| `/opt/hpc-pilot/spack-api` | Optional installed environment for the Spack daemon | root |

Client commands do not require a separate service environment. Slurm and
Warewulf remain their native services; HPC Pilot accesses their APIs.
For an existing `/opt/hpc-pilot/venv` installation, see
[Migrating existing environments](#migrating-existing-environments).

## Create the local environment

Use Python **3.11 or newer, but below 3.14** (`>=3.11,<3.14`) for the PyPI
Hermes dependency. If another virtualenv is active, run `deactivate` first,
then check your base Python and create `.venv` once. These examples select
Python 3.13:

```bash
python3.13 --version
python3.13 -m venv .venv
source .venv/bin/activate
```

If `.venv` already exists and works, skip creation and activate it. If activation
reports `No such file or directory`, either you are outside the repository root
or the environment has not been created. An existing environment under `/opt`
does not create a checkout `.venv`.

If `venv` or pip support is missing, install the matching support package for
your Python through your OS package manager before continuing.

If `python3` is the OS Python 3.9, leave it unchanged and select a compatible
interpreter explicitly. On a headnode with the existing managed Python, use:

```bash
/opt/hpc-pilot/python/cpython-3.13-linux-x86_64-gnu/bin/python3.13 -m venv .venv
```

This replaces the `python3.13 -m venv .venv` command above. An environment
created with Python 3.14 must be replaced, not upgraded with pip: deactivate
it, move it aside for rollback, and create a fresh `.venv` with Python 3.13.
Reinstall dependencies and register the Hermes plugin in the new environment.

## Install HPC Pilot

With `.venv` active, remove stale packaging output from the repository root
before following the README's installation commands:

```bash
rm -rf -- build hpc_pilot.egg-info
python -m pip install -e .

# Optional: Telegram and Discord support
python -m pip install -e '.[gateway]'

# Optional: development and API tests
python -m pip install -e '.[dev,spack-api]' httpx
```

`build` and `hpc_pilot.egg-info` are generated packaging files. If cleanup fails
with `Permission denied`, run `sudo rm -rf -- build hpc_pilot.egg-info` once,
then retry installation as your regular user. This prevents the error
`Cannot update time stamp of directory 'hpc_pilot.egg-info'` caused by files
left under another user's ownership. The directory uses an underscore:
`hpc_pilot.egg-info`.

`pyproject.toml` requires `hermes-agent>=0.16`. Pip installs Hermes and the other
required dependencies into `.venv`. Run pip as your regular user,
without sudo. The editable installation uses source from your checkout, so
keep the checkout available and rerun installation when dependencies change.

## RAG dependencies

The base HPC-Pilot installation does not include the optional embedding libraries.
Install them in the same activated `.venv` that runs chat and the RAG commands.
Packages installed in `/opt/hpc-pilot/venv` are not available in `.venv`.
The Linux CPU setup below was verified with Python **3.13.18**.

First, download and build the pinned library-only RAG wheel. The artifacts are
gitignored, so a fresh checkout needs this step even if another environment has
the package installed:

```bash
mkdir -p hpc_pilot/rag/tests/artifacts
python -m pip download --no-deps --only-binary=:all: \
  --dest hpc_pilot/rag/tests/artifacts 'rag-memory-plugin==1.0.0'
python hpc_pilot/rag/patches/build_backend_wheel.py \
  hpc_pilot/rag/tests/artifacts/rag_memory_plugin-1.0.0-py3-none-any.whl \
  hpc_pilot/rag/tests/artifacts
```

The builder checks the upstream wheel's hash and removes its native Hermes plugin
registration without changing its Python library code. The resulting version is
`1.0.0+hpcpilot.1`; install this wheel rather than stock `rag-memory-plugin`.
See the [compatibility audit](rag/COMPATIBILITY.md#reproducible-packaging-patch)
for patch details.

Install CPU-only PyTorch first, then the patched wheel with its `[neural]` extra
and the embedding-library versions verified in this environment:

```bash
python -m pip install --index-url https://download.pytorch.org/whl/cpu \
  'torch==2.15.0+cpu'
python -m pip install -c hpc_pilot/rag/constraints.txt \
  'hpc_pilot/rag/tests/artifacts/rag_memory_plugin-1.0.0+hpcpilot.1-py3-none-any.whl[neural]' \
  'torch==2.15.0+cpu' 'sentence-transformers==6.3.0' 'numpy==2.5.5' \
  'transformers==5.24.1' 'huggingface-hub==2.5.0' 'tokenizers==0.23.3' \
  'scikit-learn==1.9.1' 'scipy==1.18.1' 'setuptools==84.2.1'
python -m pip check
```

`[neural]` selects optional dependencies for local text embeddings. Sentence
Transformers runs the embedding workflow, PyTorch executes the model on CPU, and
NumPy handles vectors. These libraries do not install or replace the chat model.
Keep using `-c hpc_pilot/rag/constraints.txt` when updating RAG dependencies so
pip retains the patched distribution.

The MiniLM model weights are separate from the Python packages. Follow the
[local model setup](rag/COMPATIBILITY.md#local-embedding-model) if they are not
already in `hpc_pilot/rag/data/models/all-MiniLM-L6-v2`. Existing documents,
model weights, and indexes remain in `hpc_pilot/rag/data/` when switching venvs.
Then follow the [RAG pipeline](rag/README.md) to ingest and retrieve documents:

```bash
# For an existing index
python -m hpc_pilot.rag verify
python -m hpc_pilot.rag search 'Explain the monitoring configuration'
```

On November 30, 2026, this `.venv` passed all 31 local RAG regression tests,
dependency checks, and a separate CPU ingestion/retrieval check with network
connections blocked. The existing index also passed verification. These checks
covered embeddings, metadata, retrieval, and the Hermes integration; they did
not rerun live chat-model generation in `.venv`.

## Daily use and Hermes registration

From the repository root, activate the environment in each new shell:

```bash
source .venv/bin/activate
hash -r
python -c 'import sys; print(sys.executable); print(sys.version); print(sys.prefix)'
command -v hpc-pilot
command -v hermes
hermes --version
```

Python, HPC Pilot, and Hermes should resolve inside this checkout's `.venv`,
and Hermes should report version 0.19.0. Keep `.venv/bin` first on PATH.
Activation affects only the current shell; use `deactivate` to leave it.

For first-time configuration, run `hpc-pilot setup` and follow the
[project quick start](../README.md#quick-start) to select your API YAML and
configure a model provider. Register and enable the plugin after installation
or a change of environment or checkout location:

```bash
hpc-pilot setup-hermes
hermes plugins enable hpc-pilot --no-allow-tool-override
readlink -f ~/.hermes/plugins/hpc-pilot
```

With an editable installation, the link should point to
`hpc_pilot/hermes_plugin` in your checkout. Run registration as the user who
runs chat, without sudo. Rerun it and restart chat if the link points to an old
installation or Hermes reports `Unknown toolsets: hpc`.

After configuration:

```bash
hpc-pilot chat
python -m hpc_pilot.api spack capabilities
```

Without activation, use `.venv/bin/hpc-pilot` or `.venv/bin/python` from the
repository root. For chat, activation also makes the matching `hermes`
executable available on PATH. From another directory, use the absolute path
to your checkout's `.venv/bin/activate`.

## Tests in the same environment

From the repository root with `.venv` active:

```bash
python -m pip install -e '.[dev,spack-api]' httpx
python -m pytest hpc_pilot/api/tests -q
```

Run tests as your regular user. The project-wide test command is
`python -m pytest tests -v`.

If the local RAG tests are present, run them after installing the RAG dependencies
and provisioning the model:

```bash
HF_HUB_OFFLINE=1 HF_HUB_DISABLE_TELEMETRY=1 OMP_NUM_THREADS=2 \
  python -m unittest discover -s hpc_pilot/rag/tests -p 'test_*.py' -v
python hpc_pilot/rag/tests/smoke.py
```

`hpc_pilot/rag/tests/` is intentionally gitignored; its test scripts are not
included in fresh clones. The pipeline's `verify` and `search` commands remain
available for checking an existing index.

## Spack service environment

The Spack daemon runs as `hpc-spack-api`. Its interpreter, base Python, and
installed packages must be accessible to that account. An editable install
also requires access to the checkout, so use a non-editable installation
outside private home directories for the daemon.

An existing service environment such as `/opt/hpc-pilot/venv` can remain in
use. The examples here use `/opt/hpc-pilot/spack-api`, matching the
[Spack gateway guide](api/spack_server/README.md). Substitute your existing path
consistently if reusing it.

For a new service environment, replace `/path/to/python3` below with a
service-accessible base Python 3.11–3.13 interpreter. It must remain available
outside private home directories; do not use your checkout's `.venv/bin/python`
as the base. Skip creation if the service environment already exists:

```bash
sudo /path/to/python3 -m venv /opt/hpc-pilot/spack-api
```

From the repository root, install the service and its dependencies:

```bash
rm -rf -- build hpc_pilot.egg-info
sudo /opt/hpc-pilot/spack-api/bin/python -m pip install '.[spack-api]'
```

The removed paths are generated packaging output; cleaning them prevents
obsolete modules from entering the installed copy. Verify imports outside
the checkout:

```bash
(cd / && /opt/hpc-pilot/spack-api/bin/python -c \
  'import hpc_pilot.api.spack_server.app, uvicorn; print("Imports OK")')
namei -l /opt/hpc-pilot/spack-api/bin/python
```

Follow the gateway guide to configure approved profiles and run setup with
this service interpreter. Setup creates the account, records the interpreter
in the systemd unit, and checks imports as the service account. Installing
packages alone does not configure or start the daemon.

## Spack solver runtime

Spack selects its interpreter from `clusters.<name>.spack.server.spack_python`
in your selected API YAML. Shell activation does not change that setting.
To use the service environment for the solver, install Clingo there:

```bash
sudo /opt/hpc-pilot/spack-api/bin/python -m pip install 'clingo==5.8.0'
```

Set this value in the source YAML's `clusters.<name>.spack.server` section:

```yaml
spack_python: /opt/hpc-pilot/spack-api/bin/python
```

Clingo 5.8.0 previously passed the gateway's readiness check with Python 3.13.
Verify the chosen Python works with Clingo and Spack 0.23.1 before relying on
solves. After setup creates the service account, check imports under the clean
environment used for solver execution:

```bash
(cd / && sudo -u hpc-spack-api env -i PATH=/usr/bin:/bin PYTHONNOUSERSITE=1 \
  /opt/hpc-pilot/spack-api/bin/python -c \
  'import hpc_pilot.api.spack_server.app, uvicorn, clingo; print(clingo.__version__)')
```

From your activated client `.venv`, check capabilities:

```bash
python -m hpc_pilot.api spack capabilities
```

Runtime bootstrapping is disabled. Check `solver_ready` and perform a
concretization with an approved profile; readiness alone does not prove a full
solve. See the [concretization guide](api/spack_server/README.md#discovery-and-concretization).

## Why sudo can select the wrong Python

Sudo normally uses a different PATH from your activated shell. For service
administration, specify the service's absolute interpreter path:

```bash
sudo /opt/hpc-pilot/spack-api/bin/python --version
systemctl cat hpc-pilot-spack-api
```

The unit's `ExecStart` should use the interpreter selected during setup.
Systemd does not use your shell activation. If the interpreter path changes,
rerun setup with the new interpreter and selected YAML; restarting the old
unit alone does not change its path. Leave OS Python and sudo PATH settings
unchanged.

## Updating installed code

For the editable checkout installation, source changes take effect on the
next process start. Restart chat or other long-running processes after edits.
After changes to dependencies or package metadata, reinstall from the repository
root with `.venv` active:

```bash
python -m pip install -e .
```

Include the extras you use, for example `-e '.[dev,spack-api,gateway]'` and
`httpx` for API tests. Check which code is being imported:

```bash
python -c 'import hpc_pilot; print(hpc_pilot.__file__)'
python -m hpc_pilot.api slurm --help
```

The module path should point into your checkout. The Slurm help should include
`capabilities`, `diag`, and `accounting`; an `invalid choice` error occurs
before contacting the API and can indicate an outdated client.

For the separate non-editable service installation, reinstall during a
maintenance window, then verify outside the checkout and restart the daemon:

```bash
rm -rf -- build hpc_pilot.egg-info
sudo /opt/hpc-pilot/spack-api/bin/python -m pip install '.[spack-api]'
(cd / && /opt/hpc-pilot/spack-api/bin/python -c \
  'import hpc_pilot.api.spack_server.app, uvicorn; print("Imports OK")')
sudo systemctl restart hpc-pilot-spack-api
python -m hpc_pilot.api spack capabilities
```

Restarting interrupts pending operations. Changes to setup, server YAML, or
interpreter paths require rerunning setup with the selected YAML and `--apply`.
Client code updates alone do not require restarting Slurm or Warewulf.

## Migrating existing environments

To switch local commands from `/opt/hpc-pilot/venv` to the README's `.venv`:

1. Leave the old environment with `deactivate`, then follow creation and
   installation above from the repository root. Create a fresh `.venv`; do not
   move or rename an existing virtualenv because scripts embed absolute paths.
2. Activate `.venv`, verify command paths, and rerun `hpc-pilot setup-hermes`
   and plugin enablement. Your settings and credentials remain in `~/.hpc-pilot`
   and `~/.hermes`; the plugin link now uses the editable checkout.
   For RAG, install its [dependencies](#rag-dependencies) in `.venv` too; activating
   a different environment does not copy packages from the old one.
3. Update shell shortcuts, editor interpreter settings, and jobs intended to
   use the checkout. Restart chat and verify normal use.
4. Keep any environment still used by the Spack daemon. Switching local clients
   does not migrate the service. A service migration requires reinstalling its
   dependencies, updating `spack_python`, rerunning setup, and checking imports,
   readiness, and concretization before retiring the old environment.

Keep the base Python for every environment still in use. Do not delete `/opt`
environments or `~/.hermes` merely because local commands now use `.venv`.
