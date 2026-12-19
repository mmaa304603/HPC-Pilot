# Trusted declarative workflows (schema version 2)

This runner uses Batch 2 `OperationExecutor` contracts for every leaf operation.
It installs no public listener, credentials or host binding. Legacy CLI runbooks
remain disabled, including nested legacy service calls. The original scenario
documents describe long-term requirements; this batch does not enable patching,
reboots, shutdown or other legacy workflows.

Run the self-contained mock demonstration from the repository root:

```bash
.venv/bin/python -m hpc_pilot.api.workflows.demo
```

The demo registers two typed **mock** operations, uses a temporary SQLite store,
and performs no network calls or host commands. Expected output: planned preview
with zero writes, verified apply with two writes and four verified leaf steps.
Two distinct provisioned actors approve the exact mock operations. The fixture
secrets are generated in memory, never printed, and disappear when the demo exits.
Its automatic review is demonstration code, not a production approval service.

## Declarative contract

Trusted host code loads a document with `Workflow.parse(...)` and registers it
in `WorkflowRunner(executor, store, [workflow])`. Putting a YAML file in a skill
directory does not register it for execution. There is no arbitrary tool dispatch,
shell, URL, expression evaluator, Jinja or native body in this workflow format.

```yaml
schema_version: 2
name: inspect-test-nodes
revision: 1
required_role: admin
inputs:
  - name: nodes
    type: string_list
    max_items: 4
    max_length: 128
steps:
  - id: nodes
    kind: for_each
    items: {input: nodes}
    as: node
    steps:
      - id: inspect
        operation: slurm.node.inspect
        args:
          node: {item: node}
```

Supported input types are `string`, `integer`, `boolean` and bounded
`string_list`. Inputs without a `default` are required; unknown inputs, coercion,
control characters and excessive sizes are rejected. Scalar bounds reuse Batch 2
`InputField`. References preserve types and support only `{input: name}` and
`{item: variable}`. Results are structured records, not strings interpolated into
later arguments. Resource targets and iterations must be determinable before
execution; result-driven resource expansion is intentionally unsupported.

Step kinds:

- `operation` (default): registered operation name and typed `args`.
- `for_each`: bounded `items`, a variable name `as`, and nested `steps`. Expanded
  identifiers such as `nodes[0].inspect` are stable and persisted. Failure in any
  leaf stops the entire enclosing workflow; completed iterations are preserved.
- `wait_until`: a registered **read** operation, typed arguments and a structured
  condition. Write operations cannot be polled.

A poll condition compares the operation result's `data`, for example:

```yaml
id: await-drain
kind: wait_until
operation: slurm.node.inspect
args: {node: {input: node}}
condition: {path: [state], operator: contains, value: DRAIN}
timeout_seconds: 30
interval_seconds: 2
max_attempts: 10
```

Conditions support typed equality (`eq`), array membership (`contains`) and
numeric comparisons (`gte`, `lte`). Missing fields, type errors and backend or
policy failures stop the workflow. There is no regex success test. Deadlines and
attempt counts are durable and do not reset on resume. A reply arriving after
the deadline fails even if it satisfies the condition. Native calls are synchronous
and retain their adapter timeout: a workflow cannot cancel an in-flight native
request. Trusted hooks must bound their I/O; the runner makes no hard real-time
guarantee for arbitrary Python hooks.

Bounds: document 64 KiB; resolved inputs 32 KiB; 32 input fields; 64 steps per
block; 64 items per iteration; four nested iteration levels; 256 expanded leaves;
100 poll attempts; 1–3600 seconds per polling deadline; 1–60 seconds per sleep;
eight condition path components. Batch 2 bounds each operation's arguments and
result. Persisted run records have a 16 MiB ceiling; a journal failure prevents
further dispatch.

`risk_summary` is optional descriptive metadata on operation/poll steps. It is
not authority. The legacy `SkillStep` model also includes this previously missing
field, but legacy approval code is no longer executed.

## Preview, apply and approvals

Host calls use authenticated credentials, never caller-supplied actor/role fields:

```python
preview = runner.run(name, inputs, credential=requester_session, cluster="test")
pending = runner.run(
    name,
    inputs,
    credential=requester_session,
    cluster="test",
    mode="apply",
)
# A distinct authenticated reviewer reviews pending['actions'][...]['spec'].
runner.approve(pending["run_id"], exact_step_id, credential=reviewer_session)
resumed = runner.run(
    name,
    inputs,
    credential=requester_session,
    cluster="test",
    mode="apply",
    resume_run_id=pending["run_id"],
)
```

Default mode is `preview`. Preview authorizes every expanded leaf and invokes
only executor preview, including nested iterations and polling. It performs no
native request, approval issuance, resource reservation or sleep. It persists a
separate planned run. A preview run cannot be promoted to apply by resuming it;
start a new apply run with the reviewed inputs.

Apply stops at an approval boundary. The saved approval ID is reused on resume,
not recreated unconditionally. The executor binds approval to the exact rendered
operation/revision, arguments, resource scope, requester grants, backend binding
and five-minute expiration. Workflow approvals also carry an exact run/step
binding; the standalone operation tool cannot consume them. The reviewer must be
distinct and possess the operation authority, exact scope and `slurm.approve`.
The runner never grants
approval and never accepts approval IDs supplied in workflow inputs.

Approval records remain Batch 2's process-local authority. A saved approval
snapshot is evidence, not permission. After expiry or executor restart, an attempt
with the stale ID fails closed without mutation; another explicit resume requests
a new approval for that unexecuted/known-failed action. The reviewer must approve
it anew. Replayed approvals fail. Uncertain or accepted actions cannot request a
new approval as a substitute for reconciliation.

For the existing skill facade, trusted host code uses `with runner.bind(session):`
before `hpc_skill_run(..., mode="preview" or "apply")`. The loaded version 2 file
must match the registered document. The old `actor` and `role` keywords remain
accepted for source compatibility but provide no authority. No binding is installed
automatically. The facade returns a complete structured run dictionary; the old
`SkillRun` object and abbreviated text-output format are incompatible.

## State and recovery

Each run contains identity, exact resolved inputs, mode, cluster, actor and an
ordered list of action records. Each action contains its rendered specification,
authorization/backend fingerprint, state, approval snapshot, polling budget,
latest structured result, error and original execution result. Execution evidence
is retained when reconciliation updates the latest observation.

| State | Meaning |
| --- | --- |
| `planned` | Authorized preview or an unexecuted leaf, including one awaiting approval |
| `running` | Intent committed before dispatch; after a crash its outcome is uncertain |
| `accepted` | Native write acknowledged; required effect not yet verified; successors stop |
| `verified` | Read completed/condition matched, or write postcondition was verified |
| `failed` | Preconditions, backend, condition, timeout or iteration limit failed |
| `interrupted` | Stopped between actions, awaiting approval, or blocked by resource conflict |
| `recovery-required` | Write outcome unresolved; reservation remains and no blind retry is allowed |

Workflow `verified` means every leaf met its contract. For Slurm drain, observing
the flag and reason does not establish job completion or safe power-off.

Resume reauthenticates and reauthorizes **all** rendered leaves, including completed
ones, before backend I/O. It checks workflow content/revision, mode, actor, cluster,
resolved inputs, operation revisions, grants/backend fingerprints, action order and
prior result identity/scope/state. Invalid or corrupted records are rejected.
Completed leaves are not dispatched again. Saved observations are historical;
use explicit polling/read steps when fresh conditions are necessary.

A running/accepted/uncertain write resumes through `OperationExecutor.reconcile`,
which authenticates, checks authority and verification policy, and invokes only
the registered verification hook. True advances the action; false, denial, error
or missing verifier leaves it recovery-required. False does **not** prove that
nothing happened. This batch deliberately has no force-reset or automatic retry
for uncertain mutations. Known failed writes can be retried only by an explicit
resume with a newly approved request.

`KeyboardInterrupt` persists an interrupted record. Abrupt termination or a failed
post-dispatch journal write leaves durable `running` intent. Recovery follows the
same verification-only path. There is no claim of a transaction spanning SQLite
and native Slurm, nor of exactly-once native effects.

## Why SQLite and local locks

`WorkflowStore(private_directory)` uses SQLite transactions with
`synchronous=FULL`. Each update commits the complete state and a corruption checksum;
final completion and release of resource reservations occur in the same transaction.
This avoids torn JSON writes and uses a uniqueness constraint for all-or-none
resource reservations without adding a service dependency. A checksum detects
corruption, not malicious edits by a privileged database owner. Store directory
and database must be private and owned by the host user. Treat the store and
operation definitions as trusted data; keep them outside agent-writable paths.

All apply runs reserve their cluster/kind/resource tuples before dispatch, including
read targets. Reservations survive approval waits, failures, interruption and
process death. They are released only on verified workflow completion. Distinct
resources can proceed independently. There is no lease expiry that could authorize
a second write while the first is still running. An OS `flock` also prevents two
workers from executing/resuming the same run; the kernel releases it on process
exit. All contenders must use the same private store on a local filesystem.

This is a single-host coordination contract. It does not fence Slurm CLI users,
other installations, or direct executor calls that bypass the workflow runner.
Route coordinated work through this runner; distributed gateways require a shared
admission/fencing design. Do not deploy this database on a shared HPC filesystem
and assume distributed locking works. Failed/abandoned workflows may retain locks;
there is no agent-accessible unlock. Operator recovery/cancellation with evidence
is a subsequent batch, not an automatic timeout cleanup.

## Verification and next batch

Local tests live in the explicitly Git-ignored `../tests/test_workflows.py`.
Run with the installed development environment:

```bash
.venv/bin/python -m pytest hpc_pilot/api/tests/test_workflows.py -o addopts='' -q
```

They cover mock operations, nested mode propagation, authorization, changed resume
identity/inputs, approval replay/expiry/restart, interruption, abrupt exit,
transaction failures, uncertainty, polling limits, conflicting workers and
corrupted state. They do not establish live Slurm compatibility.

Next: add durable approval lifecycle storage and an authenticated host transport;
then operator-controlled cancellation/recovery with evidence and coordinated
admission for all writers. Validate typed native operations on an explicitly
authorized test cluster before migrating a narrow legacy runbook. Keep all other
legacy workflows disabled. No live mutation test is authorized by this demo.
