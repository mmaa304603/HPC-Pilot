# HPC Pilot — AI Agent for HPC Cluster Management

```
██╗  ██╗██████╗  █████╗      ██████╗ ██╗██╗      ██████╗ ████████╗
██║  ██║██╔══██╗██╔════╝     ██╔══██╗██║██║     ██╔═══██╗╚══██╔══╝
███████║██████╔╝██║          ██████╔╝██║██║     ██║   ██║   ██║
██╔══██║██╔═══╝ ██║          ██╔═══╝ ██║██║     ██║   ██║   ██║
██║  ██║██║     ╚██████╗     ██║     ██║███████╗╚██████╔╝   ██║
╚═╝  ╚═╝╚═╝      ╚═════╝     ╚═╝     ╚═╝╚══════╝ ╚═════╝    ╚═╝
```

HPC Pilot is an AI agent for HPC clusters built on **Hermes Agent**. It brings
Slurm, Warewulf, Spack, and Ansible into an AI chat interface, Telegram/Discord
bots, and direct CLI commands, with role checks, mutation previews, and auditing.
The model provider is configured through Hermes Agent.

Slurm, Warewulf, and Spack tools use the clients in `hpc_pilot/api/`. Slurm and
Warewulf use their native REST services; Spack uses this project's gateway.
Other subsystems, including Ansible, retain their existing execution paths.

---

## Installation

Install from the repository using Python 3.11+:

```bash
git clone https://github.com/Artlands/HPC-Pilot.git
cd HPC-Pilot
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .

# Optional: Telegram and Discord support
python -m pip install -e '.[gateway]'

# Optional: development and API tests
python -m pip install -e '.[dev,spack-api]' httpx
```

### Prerequisites

See the [environment guide](hpc_pilot/README.environments.md) for local `.venv`
setup, [RAG dependencies](hpc_pilot/README.environments.md#rag-dependencies),
and separate service environments.

| Component | Required for |
| --- | --- |
| Python 3.11+ | HPC Pilot |
| Configured model provider in Hermes Agent | AI chat and gateways |
| Slurm REST service with JWT authentication | Slurm tools |
| Warewulf REST service and API account | Warewulf tools |
| HPC-Pilot Spack gateway and bearer token | Spack tools |
| Ansible (`ansible-playbook`) | Ansible commands |

Service installation is covered in the [API guide](hpc_pilot/api/README.md).
Client machines do not need Warewulf or Spack installed. Local Slurm JWT issuance
uses `scontrol token`; remote clients need provisioned credentials.

---

## Quick Start

Run from the repository root:

```bash
# 1. Create application defaults and register the Hermes plugin.
hpc-pilot setup
hpc-pilot setup-hermes

# 2. Create your API configuration (you may choose another location).
cp -n hpc_pilot/api/api.example.yaml hpc_pilot/api/api.yaml
# Edit the copied YAML for your site before selecting it.
python -m hpc_pilot.api config use ./hpc_pilot/api/api.yaml
python -m hpc_pilot.api config validate
```

Prepare the services and credentials using the [API setup guide](hpc_pilot/api/README.md).
If you already have a configured API YAML, select it with `config use PATH`.
Then configure your model provider through Hermes and add its credentials to
`~/.hpc-pilot/.env` (for example, `ANTHROPIC_API_KEY=...`).

```bash
# 3. Check API access, then start chat.
hpc-pilot health
hpc-pilot chat
```

Try “Ping the Slurm controllers” or “Which overlays are assigned to cpu01?”
A valid YAML confirms configuration syntax and client options; `health` checks
API access. Neither establishes that every service feature is available.

### Using a different provider

Choose a model available in your Hermes configuration:

```bash
hpc-pilot chat -m YOUR_MODEL
```

For a local model, configure its provider and endpoint through Hermes first.
`hpc-pilot config set/get/show` forwards to Hermes configuration. Set
`HPC_PILOT_MODEL` in `~/.hpc-pilot/.env` to choose HPC Pilot's default model.

Configure both Hermes and your model service for at least 64,000 context tokens,
with enough memory on the model host to support that window. Verify the service's
active context size, since changing Hermes's setting alone does not change the
service's allocation.

---

## Commands

### AI agent

```bash
hpc-pilot chat                          # interactive chat
hpc-pilot chat -q "Ping Slurm"           # single query
hpc-pilot chat -m YOUR_MODEL            # configured Hermes model
hpc-pilot shell --role admin            # interactive chat with an explicit role
hpc-pilot gateway --setup               # gateway setup instructions
hpc-pilot gateway --status              # gateway configuration status
hpc-pilot gateway --start               # start configured bots
```

### Direct cluster commands

These commands need service credentials, but no model-provider API key:

```bash
hpc-pilot health
hpc-pilot slurm ping
hpc-pilot slurm nodes --json
hpc-pilot slurm jobs --json
hpc-pilot slurm jobs 12345
hpc-pilot slurm partitions
hpc-pilot slurm diag
hpc-pilot warewulf --json
hpc-pilot spack profiles
hpc-pilot spack packages --profile generic-gcc
hpc-pilot ansible PLAYBOOK               # preview by default
hpc-pilot version
```

Use a Spack profile returned by your gateway. Use `--cluster NAME` to select a
configured cluster and `--help` for each command's options. Slurm reads are now
grouped under `hpc-pilot slurm`; the former top-level `nodes` and `queue` commands
are replaced by `slurm nodes` and `slurm jobs`.

`hpc-pilot` routes service calls through application RBAC and auditing.
`hpc-pilot-api` (also `python -m hpc_pilot.api`) is the lower-level client for
setup and diagnostics. Both share clients and authentication; the lower-level
interface relies on service authorization and does not use application RBAC.

### Service coverage

| Service | Current agent tools cover |
| --- | --- |
| Slurm | Controller ping, nodes, jobs, partitions, reservations, diagnostics, shares/configuration, accounting reads; node/job updates, submission, cancellation |
| Warewulf | Nodes, profiles, images, overlays, assigned overlays and text files; node/profile creation and updates, image import/build, overlay file writes and builds |
| Spack | Profiles, compilers, packages, providers, installations, modules; asynchronous concretization, results, operation status and cancellation |

Availability depends on the deployed API. Slurm accounting requires separate
`slurmdb` endpoints. A Warewulf overlay build targets a **node's assigned overlays**.
A Spack profile is an approved solver configuration, not a named environment;
concretization resolves dependencies without installing packages.
See the [API guide](hpc_pilot/api/README.md) for contracts and setup.

CLI-only features such as Warewulf power control and image shell commands, Spack
installation/environment management, and Slurm daemon control are outside the
current service tools. Composite tools and service runbooks that depend on the
old CLI contracts remain disabled pending workflow updates. Historical code is
preserved in [tools_legacy/](tools_legacy/README.md).

---

## AI chat example

```text
You: Which overlays are assigned to cpu01?

Agent: [→ hpc_warewulf_node_overlays(node="cpu01")]
       Reports the assignments returned by Warewulf.

You: Preview rebuilding those overlays.

Agent: [→ hpc_warewulf_overlay_build(node="cpu01", dry_run=true)]
       Shows the intended build; no request is sent.

You: Apply the build.

Agent: [→ hpc_warewulf_overlay_build(node="cpu01", dry_run=false)]
       Reports the API response or error.
```

Applying this build requires an admin role and authorized Warewulf credentials.

---

## Gateway (Telegram + Discord)

Add the platform tokens alongside model credentials in `~/.hpc-pilot/.env`:

```bash
TELEGRAM_BOT_TOKEN=your-telegram-token
DISCORD_BOT_TOKEN=your-discord-token
```

```bash
hpc-pilot gateway --setup
hpc-pilot gateway --start
```

The gateway process needs access to the selected API YAML and private
credentials. Check the effective role in the audit log when deploying a gateway.

---

## Hermes Agent Plugin

The plugin in `hpc_pilot/hermes_plugin/` makes HPC tools available to the model:

```bash
hpc-pilot setup-hermes
```

This creates the plugin symlink under `~/.hermes/plugins/hpc-pilot`. Run it again
when changing installation locations or Python environments, then restart chat.

### How it works

1. Hermes loads the plugin and its operation-specific tool schemas.
2. The model selects a tool and supplies arguments.
3. The dispatcher checks the caller's role and records the invocation.
4. Service tools call Python API clients and return JSON results or errors.

The model receives tool results, not credentials. Service operations use HTTP;
local Slurm authentication may run `scontrol token` before the request. A failed
API request does not fall back to CLI execution.

---

## Self-Evolve

The existing self-evolve subsystem generates tool candidates and tests for
review. Candidates are staged before promotion into the live registry; optional
PR creation requires GitHub credentials. See
[hpc_pilot/tools/evolve.py](hpc_pilot/tools/evolve.py).
Generated tools still need review against the current API contracts.

---

## Safety model

Service mutations default to `dry_run=True`: the tool describes the intended
operation without reading credentials or sending HTTP requests. Apply explicitly
with `dry_run=False` after reviewing it. Read tools always perform their reads.

A preview does not verify target existence, server permissions, or payload
acceptance. Slurm and Warewulf use native request bodies; the deployed API schema
determines valid fields. Requests are not automatically retried. After an
interrupted write, inspect server state before deciding to retry.

Use the central dispatcher for application role checks and auditing. Calling a
Python client or tool function directly bypasses those dispatcher checks.

---

## RBAC

```bash
export HPC_PILOT_ROLE=admin   # viewer | operator | admin | superadmin
# Or select the role for one interactive session:
hpc-pilot shell --role admin
```

For the three API-backed services, higher roles inherit lower-role permissions:

| Role | Allowed operations |
| --- | --- |
| `viewer` | Service reads |
| `operator` | Reads plus Spack concretization and cancellation |
| `admin` | Above plus Slurm and Warewulf mutations |
| `superadmin` | Above; other tools retain their own minimum roles |

The default is viewer. [rbac.py](hpc_pilot/rbac.py) defines roles; each tool's
decorator declares its minimum. Roles do not grant Unix root or additional
service permissions. Requests use the configured service identity, not a separate
Slurm/Warewulf/Spack identity for each chat user.

---

## Audit log

Dispatcher calls are recorded in `~/.hpc-pilot/logs/audit.jsonl`, including actor,
role, tool, arguments, duration, and outcome. Recognized secrets are redacted.

```bash
tail -n 20 "${HPC_PILOT_HOME:-$HOME/.hpc-pilot}/logs/audit.jsonl"
```

`returncode` describes the invocation: `0` returned normally, `1` raised an error,
`126` was denied by RBAC, and `429` was rate-limited. A health call can return `0`
while reporting an unavailable service; inspect its result. A read may be logged
with `dry_run: true` while still making HTTP requests.

---

## Configuration

| Configuration | Purpose |
| --- | --- |
| `~/.hpc-pilot/config.yaml` | Application preferences, gateway, audit/rate limits, non-API cluster settings |
| `~/.hpc-pilot/.env` | Model/platform credentials and application environment settings |
| Your selected `api.yaml` | Slurm, Warewulf, and Spack client connections and server setup policy |
| Private API credential files | Service passwords and tokens |

`hpc-pilot setup` creates application YAML from `DEFAULT_CONFIG` in
[hpc_pilot/config.py](hpc_pilot/config.py) only if missing. API settings are not
copied into it. `HPC_PILOT_HOME` relocates the application's runtime directory.

Select your own API YAML once, then edit it in place:

```bash
python -m hpc_pilot.api config use /path/to/your/api.yaml
python -m hpc_pilot.api config path
python -m hpc_pilot.api config validate
```

The saved selection contains only the path. CLI commands, agent tools, and sudo
setup use the selected YAML; missing or invalid files fail without choosing a
different configuration. See the [API guide](hpc_pilot/api/README.md#configuration-and-authentication)
for authentication and server settings.

| Change | What to do next |
| --- | --- |
| API client YAML | Validate, then call `hpc-pilot health`; the next tool call reads the changes |
| API server policy | Rerun the relevant setup; Spack requires `--apply` |
| Application settings | Restart running chat/gateway; `config reload` clears only its own process's caches |
| Tool or Python code | Editable installs follow the checkout; restart running processes |
| Installed package or dependencies | Reinstall into the environment actually used; restart affected processes |
| Plugin installation location | Rerun `hpc-pilot setup-hermes`, then restart chat |

Python source changes need no separate compilation step. See the
[environment guide](hpc_pilot/README.environments.md#updating-installed-code)
if a command still loads an older installed copy.

---

## Project structure

```text
HPC-Pilot/
├── hpc_pilot/
│   ├── cli.py              # CLI entry point
│   ├── gateway.py          # Telegram + Discord gateway
│   ├── agent.py            # Hermes Agent integration
│   ├── hermes_plugin/      # Tool schemas and registration
│   ├── tools/              # Active service wrappers and other tools
│   ├── api/                # Native clients, setup, and Spack gateway
│   │   ├── api.example.yaml # Shared API configuration template
│   │   └── tests/          # Local API and tool tests (gitignored)
│   ├── config.py           # Application configuration defaults
│   ├── dispatch.py         # Role checks, auditing, and tool dispatch
│   ├── rbac.py             # Role-based access control
│   ├── audit.py            # File, syslog, and HTTP audit sinks
│   ├── approvals.py        # Approval workflow
│   ├── clusters.py         # Non-API cluster configuration
│   ├── skills/             # Runbooks; service workflows deferred
│   ├── playbooks/          # Ansible playbooks
│   └── policy/             # Policy YAML files
├── tools_legacy/           # Preserved CLI-based service tools
└── readme_legacy.md        # Preserved original README
```

- [tools_legacy/](tools_legacy/README.md): unchanged snapshots of old service tools,
  outside the runtime package. No fallback imports.
- [readme_legacy.md](readme_legacy.md): previous project README.
- [API readme_legacy.md](hpc_pilot/api/readme_legacy.md): previous API README.
- [hpc_pilot/tools/](hpc_pilot/tools/): active service wrappers and other tools.
- [hpc_pilot/api/](hpc_pilot/api/README.md): native clients, service setup, Spack gateway.

---

## Development

```bash
python -m pip install -e '.[dev,spack-api]' httpx
python -m pytest hpc_pilot/api/tests -q
```

API client, gateway, and agent-tool tests use mocks and local HTTP servers.
`hpc_pilot/api/tests/` remains gitignored, so these local tests are not included in
a normal commit. Older tests under `tests/` include retired CLI contracts and
are not the acceptance suite for the API prototype.

---

## Architecture

```text
┌───────────────────┐       ┌──────────────────────────┐
│ HPC-Pilot         │       │ Hermes Agent             │
│ Chat / Gateway    │──────▶│ Model provider + plugin  │
└───────────────────┘       └────────────┬─────────────┘
                                        │ tool calls
┌───────────────────┐                   ▼
│ Direct CLI        │──────▶┌──────────────────────────┐
└───────────────────┘       │ Dispatcher               │
                            │ RBAC · Preview · Audit   │
                            └────────────┬─────────────┘
                                         ▼
                            ┌──────────────────────────┐
                            │ Service tools            │
                            │ Python API clients       │
                            └────────────┬─────────────┘
                                         │ HTTP
                 ┌───────────────────────┼───────────────────┐
                 ▼                       ▼                   ▼
         ┌──────────────┐      ┌────────────────┐   ┌────────────────┐
         │ Slurm REST   │      │ Warewulf REST  │   │ Spack gateway  │
         │ slurmrestd   │      │ Native service │   │ Runs Spack     │
         └──────────────┘      └────────────────┘   └────────────────┘
```

This diagram shows the migrated service path. Other subsystems, including
Ansible, retain their existing execution paths.
